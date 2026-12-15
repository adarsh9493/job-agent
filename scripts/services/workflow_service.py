"""End-to-end Job Agent workflow orchestration.

Coordinates the existing Phase 2-5 services rather than reimplementing them: discovery/filtering,
full-JD matching, ranked opportunity review, tailoring preparation, Answer Bank question review,
tracker updates, explicit human submission approval, and resumable workflow state.

State is persisted in the resolved profile's `runtime/workflow.json`. No workflow function clicks
a browser or submits an application; submission can only be recorded after explicit human approval.
"""
from __future__ import annotations

import copy
import hashlib
import os
import re
import shutil
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
_SCAN = Path(__file__).resolve().parents[1] / "scan"
for _entry in (str(_RUNTIME), str(_SCAN)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import profile_paths  # noqa: E402
from . import (  # noqa: E402
    answer_bank_service as banks,
    candidate_evidence_service as evidence_service,
    jd_analysis_service,
    job_normalization,
    matching_service,
    preferences_service,
    privacy,
    profile_service,
    storage,
    tracker_service,
)

SCHEMA_VERSION = 1
ROOT = profile_paths.ROOT
BUILD_ALL = ROOT / "scripts" / "tailoring" / "build_all.py"

STAGE_DISCOVERED = "Discovered"
STAGE_ANALYZED = "Analyzed"
STAGE_READY_REVIEW = "Ready for review"
STAGE_RESUME_PREPARED = "Resume prepared"
STAGE_QUESTIONS_REVIEWED = "Application questions reviewed"
STAGE_READY_SUBMISSION = "Ready for submission"
STAGE_SUBMITTED = "Submitted by user"
STAGE_FOLLOW_UP = "Follow-up / completed"
STAGES = (
    STAGE_DISCOVERED, STAGE_ANALYZED, STAGE_READY_REVIEW, STAGE_RESUME_PREPARED,
    STAGE_QUESTIONS_REVIEWED, STAGE_READY_SUBMISSION, STAGE_SUBMITTED, STAGE_FOLLOW_UP,
)

REVIEW_FIELDS = (
    "strong_matching_qualifications", "partially_matching_qualifications",
    "transferable_experience", "missing_qualifications", "mandatory_requirement_gaps",
    "preferred_qualification_gaps", "items_requiring_confirmation", "potential_constraints",
)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _default_state() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": storage.today(),
        "opportunities": {},
        "order": [],
        "active_job": None,
        "omitted": [],
        "filtered": [],
        "last_discovery": {},
    }


def _preserve_corrupt_workflow(path: Path) -> str:
    """Copy an unreadable/corrupt workflow state aside before a new state can replace it."""
    try:
        raw = Path(path).read_bytes()
        digest = hashlib.sha1(raw).hexdigest()[:8]
        backup = Path(path).with_name(f"{Path(path).stem}.corrupt-{digest}{Path(path).suffix}")
        if not backup.exists():
            temporary = backup.with_suffix(backup.suffix + ".tmp")
            temporary.write_bytes(raw)
            os.replace(temporary, backup)
        return str(backup)
    except OSError:
        return ""


def load_workflow_state(root=None) -> dict:
    path = profile_paths.workflow_path(root)
    data = storage.read_json(path, default=None)
    if not isinstance(data, dict) or not isinstance(data.get("opportunities"), dict):
        if path.is_file():
            _preserve_corrupt_workflow(path)
        return _default_state()
    state = _default_state()
    state.update(data)
    state["order"] = [key for key in data.get("order", []) if key in state["opportunities"]]
    for key in state["opportunities"]:
        if key not in state["order"]:
            state["order"].append(key)
    return state


def save_workflow_state(state: dict, root=None) -> None:
    state["schema_version"] = SCHEMA_VERSION
    state["updated_at"] = storage.today()
    storage.write_json(profile_paths.workflow_path(root), state)


def _transition(entry: dict, stage: str, note: str = "") -> None:
    entry.setdefault("history", [])
    if entry.get("state") != stage:
        entry["state"] = stage
        entry["history"].append({"stage": stage, "at": _now(), "note": note})
        entry["updated_at"] = _now()


def _key_part(value, fallback="job") -> str:
    text = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return (text[:60] or fallback).strip("-")


def opportunity_key(job: dict) -> str:
    if job.get("key"):
        return str(job["key"])
    company = job_normalization.clean_text(job.get("company")).lower()
    title = job_normalization.clean_text(job.get("title")).lower()
    raw_id = job_normalization.clean_text(job.get("job_id"))
    job_id = re.sub(r"[^a-z0-9]", "", raw_id.lower())
    url = job_normalization.canonical_url(job.get("url"))
    seed = "|".join((company, title, job_id, url))
    digest = hashlib.sha1(seed.encode("utf-8", "replace")).hexdigest()[:8]
    slug = _key_part(f"{company} {title}")
    return f"{slug or 'job'}-{digest}"


def _folder_name(job: dict, today: date) -> str:
    def clean(value, fallback=""):
        text = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "").strip()).strip("_.")
        return text[:48] or fallback

    company = clean(job.get("company"), "Company")
    title = clean(job.get("title"), "Role")
    ident = clean(job.get("job_id"), "")
    date_part = job.get("posted") or today.isoformat()
    date_part = str(date_part)[:10] if isinstance(date_part, str) else today.isoformat()
    parts = [company, title]
    if ident:
        parts.append(ident)
    parts.append(date_part)
    return "_".join(parts)


def _company_key(name: str) -> str:
    try:
        from sweep import key as sweep_key
        return sweep_key(name)
    except Exception:
        return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def _parse_date(value):
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _job_identity_keys(job: dict) -> set[str]:
    if not isinstance(job, dict):
        return set()
    return job_normalization.job_identity_keys(job)


def _existing_state_entry(state: dict, job: dict):
    """Find an existing workflow opportunity matching normalized identity keys."""
    wanted = _job_identity_keys(job)
    if not wanted:
        return None, None
    for key in state.get("order", []):
        entry = state.get("opportunities", {}).get(key)
        if not isinstance(entry, dict):
            continue
        stored_job = entry.get("job") if isinstance(entry.get("job"), dict) else {}
        if wanted & _job_identity_keys(stored_job):
            return key, entry
    return None, None


def _freshness_for(job: dict, *, max_days: int = 7, today: date | None = None) -> dict:
    return job_normalization.freshness(job if isinstance(job, dict) else {},
                                       today=today, max_days=max_days)


def _duplicate_info(job: dict, root=None, ignore_folder=None) -> dict:
    """Check tracker and existing job-folder metadata for duplicate applications."""
    company = job_normalization.clean_text(job.get("company"))
    title = job_normalization.clean_text(job.get("title"))
    job_id = job_normalization.clean_text(job.get("job_id"))
    url = job_normalization.clean_url(job.get("url"))
    if not company:
        return {"duplicate": False}
    company_norm = job_normalization.company_key(company)
    job_id_norm = re.sub(r"[^a-z0-9]", "", job_id.lower())
    url_canon = job_normalization.canonical_url(url)
    tracker_missing = False
    queries = []
    if job_id:
        queries.append({"job_id": job_id})
    if url:
        queries.append({"url": url})
    if not queries and title:
        queries.append({"title": title})
    try:
        for query in queries:
            result = tracker_service.has_applied(company, root=root, **query)
            tracker_missing = tracker_missing or bool(result.get("tracker_missing"))
            if result.get("applied"):
                return {"duplicate": True, "source": "tracker", "detail": result}
        # Normalized fallback for URL tracking params, ID punctuation, and case variants.
        listing = tracker_service.list_applications(root)
        if not listing.get("ok"):
            tracker_missing = tracker_missing or listing.get("status") == "Missing"
        for row in listing.get("applications", []):
            if job_normalization.company_key(row.get("company")) != company_norm:
                continue
            row_id = re.sub(r"[^a-z0-9]", "",
                            job_normalization.clean_text(row.get("job_id")).lower())
            row_url = job_normalization.canonical_url(row.get("job_url"))
            if job_id_norm and row_id and row_id == job_id_norm:
                return {"duplicate": True, "source": "tracker", "detail": {
                    "applied": True, "title": row.get("job_title"),
                    "status": row.get("status"), "date": row.get("date_applied"),
                    "matched": "normalized_job_id",
                }}
            if url_canon and row_url and row_url == url_canon:
                return {"duplicate": True, "source": "tracker", "detail": {
                    "applied": True, "title": row.get("job_title"),
                    "status": row.get("status"), "date": row.get("date_applied"),
                    "matched": "normalized_url",
                }}
            if (not job_id_norm and not url_canon and title
                    and job_normalization.clean_text(row.get("job_title")).lower()
                    == title.lower()):
                return {"duplicate": True, "source": "tracker", "detail": {
                    "applied": True, "title": row.get("job_title"),
                    "status": row.get("status"), "date": row.get("date_applied"),
                    "matched": "normalized_title",
                }}
    except Exception:
        pass
    ignore_path = None
    if ignore_folder:
        try:
            ignore_path = Path(ignore_folder).resolve()
        except OSError:
            ignore_path = Path(ignore_folder)
    for directory in (profile_paths.current_dir(root), profile_paths.archive_dir(root)):
        if not directory.is_dir():
            continue
        for folder in directory.iterdir():
            if not folder.is_dir():
                continue
            if ignore_path is not None:
                try:
                    if folder.resolve() == ignore_path:
                        continue
                except OSError:
                    pass
            for name in ("tailoring.json", "job.json", "job-meta.json"):
                meta = storage.read_json(folder / name, default=None)
                if not isinstance(meta, dict):
                    continue
                meta_id = re.sub(r"[^a-z0-9]", "",
                                 job_normalization.clean_text(meta.get("job_id")).lower())
                meta_url = job_normalization.canonical_url(meta.get("url"))
                same_id = bool(job_id_norm and meta_id and meta_id == job_id_norm)
                same_url = bool(url_canon and meta_url and meta_url == url_canon)
                same_title = bool(
                    company and title and meta.get("company") and meta.get("title")
                    and job_normalization.company_key(meta.get("company")) == company_norm
                    and job_normalization.clean_text(meta.get("title")).lower()
                    == title.lower()
                )
                identity_match = bool(_job_identity_keys(job) & _job_identity_keys(meta))
                if same_id or same_url or same_title or identity_match:
                    return {"duplicate": True, "source": "job_folder", "folder": str(folder)}
    return {"duplicate": False, "tracker_missing": tracker_missing}


def _excluded_by_preferences(job: dict, preferences: dict, jd_text: str) -> str | None:
    searchable = " ".join([
        str(job.get("title", "")), str(job.get("company", "")),
        str(job.get("location", "")), str(jd_text or ""),
    ]).lower()
    for phrase in [*(preferences.get("hard_exclusions") or []),
                   *(preferences.get("exclusions") or [])]:
        text = str(phrase or "").strip().lower()
        if text and text in searchable:
            return f"configured exclusion matched: {phrase}"
    return None


def _title_filter(title: str, include_adjacent: bool):
    from fresh_scan import classify_title
    info = classify_title(title)
    if info["scope"] == "excluded":
        return f"title excluded ({info['reason']})"
    if info["scope"] == "adjacent" and not include_adjacent:
        return "adjacent-title (enable --include-adjacent for full-JD review)"
    return None


def _approval_matches(job: dict, approved_companies: list[str]) -> bool:
    if not approved_companies:
        return False
    wanted = _company_key(job.get("company", ""))
    if not wanted:
        return False
    return any(_company_key(name) == wanted or wanted in _company_key(name) or
               _company_key(name) in wanted for name in approved_companies)


def _initial_stage(match_result: dict) -> tuple[str, list[str]]:
    if match_result.get("analysis_completeness") == "missing":
        return STAGE_DISCOVERED, [STAGE_DISCOVERED]
    if match_result.get("tier") in ("A", "B", "C"):
        return STAGE_READY_REVIEW, [STAGE_DISCOVERED, STAGE_ANALYZED, STAGE_READY_REVIEW]
    return STAGE_ANALYZED, [STAGE_DISCOVERED, STAGE_ANALYZED]


_JD_NON_METADATA_JOB_FIELDS = {
    "jd_text", "description", "jd_path", "title", "company", "location", "url",
    "job_id", "posted", "source", "folder", "key", "job_folder",
}


def _jd_meta_record(existing: dict | None, text: str, incoming: dict | None = None) -> dict:
    now = _now()
    meta = dict(existing) if isinstance(existing, dict) else {}
    incoming = incoming if isinstance(incoming, dict) else {}
    source = incoming.get("source") or meta.get("source") or ("scanner" if text else "none")
    result = {
        "source": source,
        "updated_at": now if text else meta.get("updated_at", ""),
        "chars": len(text),
    }
    if meta.get("attached_at"):
        result["attached_at"] = meta["attached_at"]
    if meta.get("filename"):
        result["filename"] = meta["filename"]
    if meta.get("changed_after_submission"):
        result["changed_after_submission"] = True
    for key, value in incoming.items():
        if value is not None:
            result[key] = value
    return result


def _invalidate_after_jd_change(entry: dict, note: str) -> bool:
    """Revoke review/approval gates whose evidence no longer matches the changed JD."""
    submission = entry.get("submission") if isinstance(entry.get("submission"), dict) else {}
    if entry.get("state") in (STAGE_SUBMITTED, STAGE_FOLLOW_UP) or submission.get("submitted"):
        entry.setdefault("jd_meta", {})["changed_after_submission"] = True
        entry["updated_at"] = _now()
        return False
    changed = False
    resume = entry.setdefault("resume", {})
    if resume.get("prepared") or resume.get("reviewed"):
        resume["prepared"] = False
        resume["reviewed"] = False
        resume["invalidated_at"] = _now()
        resume["invalidated_reason"] = note
        changed = True
    if entry.get("questions_reviewed"):
        entry["questions_reviewed"] = False
        changed = True
    if submission.get("approved"):
        submission["approved"] = False
        submission["approved_at"] = ""
        submission["approval_note"] = f"revoked: {note}"
        changed = True
    if changed:
        entry["updated_at"] = _now()
    return changed


def _upsert_entry(state: dict, job: dict, jd_text: str, match_result: dict,
                  root=None, today=None, jd_meta=None) -> dict:
    key = opportunity_key(job)
    today = today or date.today()
    existing = state["opportunities"].get(key)
    result = copy.deepcopy(match_result)
    result["workflow_key"] = key
    result["job"]["key"] = key
    if job.get("source"):
        result["job"]["source"] = job["source"]
    if job.get("posted") and not result["job"].get("posted"):
        result["job"]["posted"] = job["posted"]
    for extra_key, extra_value in job.items():
        if extra_key in _JD_NON_METADATA_JOB_FIELDS:
            continue
        if extra_key not in result["job"]:
            result["job"][extra_key] = copy.deepcopy(extra_value)
    stage, stages = _initial_stage(result)
    now = _now()
    if existing:
        entry = existing
        old_jd = str(entry.get("jd_text") or "")
        new_jd = str(jd_text or "")
        if not new_jd and old_jd:
            new_jd = old_jd
        jd_changed = bool(old_jd.strip() and new_jd.strip() and old_jd != new_jd)
        if jd_changed:
            _invalidate_after_jd_change(entry, "job description updated during discovery")
        old_meta = entry.get("jd_meta") if isinstance(entry.get("jd_meta"), dict) else {}
        if new_jd != old_jd or not old_meta:
            entry["jd_meta"] = _jd_meta_record(old_meta, new_jd, jd_meta)
        elif isinstance(jd_meta, dict):
            entry["jd_meta"] = {**old_meta, **{k: v for k, v in jd_meta.items()
                                               if v is not None}}
        entry["job"] = result["job"]
        entry["jd_text"] = new_jd
        entry["match"] = result
        if entry.get("state") in (None, "", STAGE_DISCOVERED, STAGE_ANALYZED,
                                  STAGE_READY_REVIEW) or jd_changed:
            if entry.get("state") != stage:
                note = ("job description updated during discovery; re-evaluation required"
                        if jd_changed else "workflow discovery/evaluation refresh")
                _transition(entry, stage, note)
        else:
            entry.setdefault("history", [])
            entry["updated_at"] = now
    else:
        folder = job.get("folder") or job.get("job_folder") or ""
        entry = {
            "key": key,
            "job": result["job"],
            "jd_text": jd_text,
            "jd_meta": _jd_meta_record(None, jd_text, jd_meta),
            "match": result,
            "state": stages[0],
            "history": [{"stage": stages[0], "at": now, "note": "discovered"}],
            "selected": False,
            "folder": str(folder) if folder else "",
            "resume": {
                "prepared": False, "reviewed": False, "generated_files": [],
                "last_error": "", "brief": "",
            },
            "questions": [],
            "questions_reviewed": False,
            "legal_confirmations": {},
            "submission": {
                "approved": False, "approved_at": "", "approval_note": "",
                "submitted": False, "submitted_at": "", "confirmation_file": "",
                "tracker_recorded": False, "tracker_error": "",
            },
            "created_at": now,
            "updated_at": now,
        }
        for stage_name in stages[1:]:
            _transition(entry, stage_name, "initial workflow evaluation")
        state["opportunities"][key] = entry
        state["order"].append(key)
    entry["match"]["workflow_state"] = entry["state"]
    return entry


def discover_jobs(root=None, postings=None, *, include_adjacent=False, max_days=7,
                  today=None, require_fresh=True, jd_fetcher=None, scanner=None,
                  companies=None, profile=None, preferences=None,
                  candidate_evidence=None, scan_report=None) -> dict:
    """Discover, filter, retrieve JD, analyze, evaluate, and rank opportunities."""
    if postings is None and callable(scanner):
        try:
            postings = scanner()
        except Exception as error:
            return {"ok": False, "error": f"scanner failed: {error}", "opportunities": [],
                    "filtered": [], "omitted": []}
    if postings is None:
        postings = []
    if not isinstance(postings, list):
        return {"ok": False, "error": "postings must be a list", "opportunities": [],
                "filtered": [], "omitted": []}
    today = _parse_date(today) or date.today()
    read = profile_service.read_profile(root)
    if profile is None:
        profile = read["profile"] if read["valid"] else None
    profile_valid = bool(profile)
    if preferences is None:
        preferences = preferences_service.load_preferences(root) if profile_valid else {}
    preferences = preferences if isinstance(preferences, dict) else {}
    approved = list(companies) if companies is not None else \
        preferences_service.approved_companies(root)
    if candidate_evidence is None:
        candidate_evidence = evidence_service.load_candidate_evidence(root)
    warnings = []
    if not profile_valid:
        warnings.append("profile.json is missing or invalid; complete onboarding before relying "
                        "on match results")
    if not approved:
        warnings.append("no approved companies configured; all postings are filtered out")
    if candidate_evidence.get("warnings"):
        warnings.extend(candidate_evidence["warnings"])
    if isinstance(scan_report, dict):
        for warning in scan_report.get("warnings") or []:
            text = str(warning).strip()
            if text and text not in warnings:
                warnings.append(text)

    state = load_workflow_state(root)
    filtered = []
    results = []
    tracker_missing = False
    seen_identities: set[str] = set()
    quality = {
        "malformed": 0, "incomplete": 0, "duplicates": 0,
        "unknown_date": 0, "invalid_url": 0, "issues": {},
    }

    def _quality_issue(name: str) -> None:
        quality["issues"][name] = quality["issues"].get(name, 0) + 1

    for raw in postings:
        if not isinstance(raw, dict):
            quality["malformed"] += 1
            _quality_issue("not_object")
            filtered.append({"job": {}, "reason": "invalid posting entry"})
            continue
        job, problems = job_normalization.normalize_posting(raw)
        if job is None or "missing_title" in problems:
            quality["malformed"] += 1
            for problem in (problems or ["missing_title"]):
                _quality_issue(problem)
            filtered.append({"job": job or {}, "reason": "invalid posting entry (missing title)"})
            continue
        for problem in problems:
            _quality_issue(problem)
        if "invalid_url" in problems:
            quality["invalid_url"] += 1
        record_incomplete = bool(
            not job.get("posted")
            or any(problem in ("missing_url", "invalid_url", "invalid_posted_date")
                   for problem in problems)
        )
        if record_incomplete:
            quality["incomplete"] += 1
        job["source"] = job.get("source") or "scanner"
        title = str(job.get("title") or "")
        existing_key, existing_entry = _existing_state_entry(state, job)
        incoming_jd = str(job.get("jd_text") or job.get("description") or "")
        existing_jd = str(existing_entry.get("jd_text") or "") if existing_entry else ""
        existing_meta = (existing_entry.get("jd_meta") or {}) if existing_entry else {}
        reuse_existing_jd = bool(existing_jd) and (
            not incoming_jd or existing_meta.get("source") == "manual"
        )
        jd_text = existing_jd if reuse_existing_jd else incoming_jd
        if not reuse_existing_jd and not jd_text and job.get("jd_path"):
            try:
                jd_text = Path(job["jd_path"]).read_text(encoding="utf-8-sig",
                                                         errors="replace")
            except OSError as error:
                warnings.append(f"JDs unavailable for {title or 'posting'}: {error}")
        if not reuse_existing_jd and not jd_text and callable(jd_fetcher):
            try:
                fetched = jd_fetcher(job)
                if isinstance(fetched, str):
                    jd_text = fetched
                elif isinstance(fetched, dict):
                    jd_text = str(fetched.get("jd_text") or fetched.get("description") or "")
            except Exception as error:
                warnings.append(f"JD retrieval failed for {title or 'posting'}: {error}")
        job["jd_text"] = jd_text

        if not _approval_matches(job, approved):
            filtered.append({"job": job, "reason": "company not in approved list"})
            continue
        exclusion = _excluded_by_preferences(job, preferences, jd_text)
        if exclusion:
            filtered.append({"job": job, "reason": exclusion})
            continue
        posted = _parse_date(job.get("posted"))
        if posted is None and require_fresh:
            quality["unknown_date"] += 1
            filtered.append({"job": job, "reason": "unknown posting date"})
            continue
        if posted is not None and (today - posted).days > max_days:
            filtered.append({"job": job,
                             "reason": f"older than {max_days} days (posted {posted.isoformat()})"})
            continue
        title_reason = _title_filter(title, include_adjacent)
        if title_reason:
            filtered.append({"job": job, "reason": title_reason})
            continue
        identities = _job_identity_keys(job)
        if identities & seen_identities:
            quality["duplicates"] += 1
            filtered.append({"job": job, "reason": "duplicate (same scan)"})
            continue
        seen_identities |= identities
        ignore_folder = ""
        if existing_entry:
            ignore_folder = existing_entry.get("folder") or ""
            if existing_key:
                job["key"] = existing_key
        duplicate = _duplicate_info(job, root, ignore_folder=ignore_folder or None)
        if duplicate.get("tracker_missing"):
            tracker_missing = True
        if duplicate.get("duplicate"):
            quality["duplicates"] += 1
            filtered.append({"job": job,
                             "reason": f"duplicate ({duplicate.get('source', 'known')})"})
            continue
        try:
            match_result = matching_service.evaluate_job(
                job, profile=profile, preferences=preferences,
                candidate_evidence=candidate_evidence, root=root,
            )
        except Exception as error:
            filtered.append({"job": job, "reason": f"matching failed: {error}"})
            continue
        if not match_result["job"].get("url") and job.get("url"):
            match_result["job"]["url"] = job["url"]
        jd_meta = None
        if jd_text and not reuse_existing_jd:
            jd_meta = {"source": "scanner"}
        entry = _upsert_entry(state, job, jd_text, match_result, root=root, today=today,
                              jd_meta=jd_meta)
        results.append(copy.deepcopy(entry["match"]))
        state["opportunities"][entry["key"]]["match"]["workflow_state"] = entry["state"]

    ranked, omitted = matching_service.rank_evaluated(results)
    for result in ranked:
        key = result.get("workflow_key")
        result["freshness"] = _freshness_for(result.get("job", {}), max_days=max_days,
                                             today=today)
        if key in state["opportunities"]:
            state["opportunities"][key]["match"] = result
            state["opportunities"][key]["match"]["workflow_key"] = key
            state["opportunities"][key]["match"]["workflow_state"] = \
                state["opportunities"][key]["state"]
    state["omitted"] = omitted
    state["filtered"] = filtered
    state["last_discovery"] = {
        "generated_at": _now(),
        "reviewed": len(ranked),
        "filtered": len(filtered),
        "omitted": len(omitted),
        "warnings": warnings,
        "tracker_missing": tracker_missing,
        "quality": quality,
        "filters": {"include_adjacent": include_adjacent, "max_days": max_days,
                    "require_fresh": require_fresh},
    }
    if isinstance(scan_report, dict):
        state["last_discovery"]["scan_report"] = copy.deepcopy(scan_report)
    save_workflow_state(state, root)

    opportunities = []
    for result in ranked:
        key = result.get("workflow_key")
        entry = state["opportunities"].get(key, {})
        item = copy.deepcopy(result)
        item["workflow_key"] = key
        item["workflow_state"] = entry.get("state", STAGE_DISCOVERED)
        if not item.get("freshness"):
            item["freshness"] = _freshness_for(item.get("job", {}), max_days=max_days,
                                               today=today)
        opportunities.append(item)
    return {
        "ok": True,
        "profile_root": str(profile_paths.profile_root(root)),
        "generated_at": _now(),
        "opportunities": opportunities,
        "ranked": opportunities,
        "omitted": omitted,
        "filtered": filtered,
        "warnings": warnings,
        "quality": quality,
        "counts": {"reviewed": len(opportunities), "filtered": len(filtered),
                   "omitted": len(omitted)},
    }


def attach_job_description(root=None, key=None, *, jd_text=None, jd_path=None,
                           today=None, profile=None, preferences=None,
                           candidate_evidence=None, source="manual",
                           filename="") -> dict:
    """Attach/refresh a complete JD for an opportunity and re-evaluate it safely."""
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    text = str(jd_text or "")
    if not text and jd_path:
        try:
            text = Path(jd_path).read_text(encoding="utf-8-sig", errors="replace")
        except OSError as error:
            return {"ok": False, "error": f"could not read JD: {error}"}
    if not text.strip():
        return {"ok": False, "error": "job description text is required"}
    if profile is None:
        read = profile_service.read_profile(root)
        profile = read["profile"] if read["valid"] else None
    if preferences is None:
        preferences = preferences_service.load_preferences(root) if profile else {}
    if candidate_evidence is None:
        candidate_evidence = evidence_service.load_candidate_evidence(root)
    old_text = str(entry.get("jd_text") or "")
    changed = bool(old_text.strip()) and old_text != text
    old_meta = entry.get("jd_meta") if isinstance(entry.get("jd_meta"), dict) else {}
    job = dict(entry["job"])
    job["jd_text"] = text
    if jd_path:
        job["jd_path"] = str(jd_path)
    try:
        result = matching_service.evaluate_job(
            job, profile=profile, preferences=preferences,
            candidate_evidence=candidate_evidence, root=root,
        )
    except Exception as error:
        return {
            "ok": False,
            "error": f"re-evaluation failed; existing opportunity was not changed: {error}",
            "workflow_key": key,
            "workflow_state": entry.get("state"),
        }
    merged_job = dict(entry["job"])
    merged_job.update(result.get("job") or {})
    merged_job["key"] = key
    result["job"] = merged_job
    result["workflow_key"] = key
    invalidated = False
    if changed:
        invalidated = _invalidate_after_jd_change(entry, "job description attached/replaced")
    entry["job"] = merged_job
    entry["jd_text"] = text
    now = _now()
    incoming_meta = {"source": source or "manual"}
    if filename:
        incoming_meta["filename"] = filename
    if not old_meta.get("attached_at") or changed:
        incoming_meta["attached_at"] = now
    entry["jd_meta"] = _jd_meta_record(old_meta, text, incoming_meta)
    if changed:
        entry["jd_meta"]["changed_at"] = now
    entry["match"] = result
    if entry["state"] in (STAGE_DISCOVERED, STAGE_ANALYZED, STAGE_READY_REVIEW) or (
            invalidated and entry["state"] not in (STAGE_SUBMITTED, STAGE_FOLLOW_UP)):
        stage, _ = _initial_stage(result)
        if entry["state"] != stage or changed:
            _transition(entry, stage, "job description attached/re-evaluated")
    else:
        entry["updated_at"] = now
    entry["match"]["workflow_state"] = entry["state"]
    # Re-rank all evaluated opportunities without dropping stored jobs.
    all_results = []
    for job_key in state["order"]:
        stored = state["opportunities"].get(job_key)
        if stored and stored.get("match"):
            item = copy.deepcopy(stored["match"])
            item["workflow_key"] = job_key
            item["workflow_state"] = stored.get("state", STAGE_DISCOVERED)
            all_results.append(item)
    try:
        ranked, omitted = matching_service.rank_evaluated(all_results)
    except Exception as error:
        return {
            "ok": False,
            "error": f"re-ranking failed; existing opportunity was not changed: {error}",
            "workflow_key": key,
            "workflow_state": state["opportunities"][key].get("state"),
        }
    for item in ranked:
        job_key = item.get("workflow_key")
        if job_key in state["opportunities"]:
            state["opportunities"][job_key]["match"] = item
            state["opportunities"][job_key]["match"]["workflow_key"] = job_key
            state["opportunities"][job_key]["match"]["workflow_state"] = \
                state["opportunities"][job_key]["state"]
    state["omitted"] = omitted
    save_workflow_state(state, root)
    ranked_item = next((item for item in ranked if item.get("workflow_key") == key), result)
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": state["opportunities"][key]["state"],
        "match": ranked_item,
        "ranked": ranked,
        "omitted": omitted,
        "jd_meta": copy.deepcopy(entry["jd_meta"]),
        "jd_changed": changed,
        "approvals_invalidated": invalidated,
    }


def _review_summary(entry: dict, result: dict, max_days: int = 7) -> dict:
    job = result.get("job", entry.get("job", {}))
    summary = {
        "workflow_key": entry.get("key"),
        "workflow_state": entry.get("state"),
        "selected": bool(entry.get("selected")),
        "title": job.get("title", ""),
        "company": job.get("company", ""),
        "location": job.get("location", ""),
        "work_mode": job.get("work_mode", "unknown"),
        "url": job.get("url", ""),
        "job_id": job.get("job_id", ""),
        "source": job.get("source", ""),
        "posted": job.get("posted", ""),
        "freshness": _freshness_for(job, max_days=max_days),
        "jd_meta": copy.deepcopy(entry.get("jd_meta") or {}),
        "tier": result.get("tier"),
        "tier_label": result.get("tier_label"),
        "match_score": result.get("match_score"),
        "analysis_completeness": result.get("analysis_completeness"),
        "status": result.get("status"),
        "confidence": result.get("confidence"),
        "ranking": result.get("ranking", {}),
        "ranking_reason": result.get("ranking", {}).get("reason", ""),
        "explanation": result.get("explanation", ""),
        "needs_confirmation": result.get("needs_confirmation", False),
        "hard_constraint": result.get("hard_constraint", False),
        "job": copy.deepcopy(job),
    }
    for field in REVIEW_FIELDS:
        summary[field] = list(result.get(field, []))
    return summary


def review_opportunities(root=None, *, tiers=None, min_score=None, include_incomplete=True,
                         show_omitted=True, text=False) -> dict:
    state = load_workflow_state(root)
    results = []
    for key in state["order"]:
        entry = state["opportunities"].get(key)
        if not entry or not entry.get("match"):
            continue
        item = copy.deepcopy(entry["match"])
        item["workflow_key"] = key
        item["workflow_state"] = entry.get("state", STAGE_DISCOVERED)
        results.append(item)
    ranked, omitted = matching_service.rank_evaluated(
        results, tiers=tiers, min_score=min_score, include_incomplete=include_incomplete
    )
    summaries = []
    discovery_filters = (state.get("last_discovery") or {}).get("filters") or {}
    max_days = discovery_filters.get("max_days", 7)
    try:
        max_days = int(max_days)
    except (TypeError, ValueError):
        max_days = 7
    for result in ranked:
        key = result.get("workflow_key")
        entry = state["opportunities"].get(key)
        if entry:
            summaries.append(_review_summary(entry, result, max_days=max_days))
    omitted_summary = []
    if show_omitted:
        for item in omitted:
            job = item.get("job", {})
            omitted_summary.append({
                "title": job.get("title", ""), "company": job.get("company", ""),
                "location": job.get("location", ""), "url": job.get("url", ""),
                "tier": item.get("tier"), "status": item.get("status"),
                "reason": item.get("reason", ""),
            })
    report = {
        "ok": True,
        "profile_root": str(profile_paths.profile_root(root)),
        "ranked": summaries,
        "omitted": omitted_summary,
        "filtered": state.get("filtered", []) if show_omitted else [],
        "filters": {"tiers": sorted(tiers) if tiers else None, "min_score": min_score,
                    "include_incomplete": include_incomplete},
        "last_discovery": state.get("last_discovery", {}),
    }
    report["text"] = render_review_text(report)
    return report


def render_review_text(report: dict) -> str:
    lines = []
    if not report.get("ranked"):
        lines.append("No opportunities to review.")
    for item in report.get("ranked", []):
        lines.append(
            f"{item.get('ranking', {}).get('rank', '?')}. {item.get('title', '?')} "
            f"@ {item.get('company', '?')} — {item.get('location', '?')} "
            f"[{item.get('work_mode', 'unknown')}]"
        )
        lines.append(f"   URL: {item.get('url', '') or '(none)'}")
        lines.append(
            f"   Tier: {item.get('tier') or 'Incomplete'} ({item.get('tier_label')}) | "
            f"Score: {item.get('match_score') if item.get('match_score') is not None else 'n/a'}"
            f" | Analysis: {item.get('analysis_completeness')} | Status: {item.get('status')}"
        )
        lines.append(f"   Key: {item.get('workflow_key')} | State: {item.get('workflow_state')}")
        for label, field in (
            ("Strong matches", "strong_matching_qualifications"),
            ("Transferable", "transferable_experience"),
            ("Missing mandatory", "mandatory_requirement_gaps"),
            ("Preferred gaps", "preferred_qualification_gaps"),
            ("Needs confirmation", "items_requiring_confirmation"),
        ):
            value = item.get(field) or []
            if value:
                lines.append(f"   {label}: " + "; ".join(str(v) for v in value[:6]))
        if item.get("ranking_reason"):
            lines.append(f"   Ranking: {item['ranking_reason']}")
        if item.get("explanation"):
            lines.append(f"   Explanation: {item['explanation']}")
    omitted = report.get("omitted") or []
    if omitted:
        lines.append(f"Omitted by explicit filters ({len(omitted)}):")
        for item in omitted:
            lines.append(f"  - {item.get('title', '?')} @ {item.get('company', '?')} "
                         f"({item.get('tier') or 'Incomplete'}): {item.get('reason')}")
    filtered = report.get("filtered") or []
    if filtered:
        lines.append(f"Filtered during discovery ({len(filtered)}):")
        for item in filtered[:20]:
            job = item.get("job", {})
            lines.append(f"  - {job.get('title', '?')} @ {job.get('company', '?')}: "
                         f"{item.get('reason')}")
    return "\n".join(lines)


def inspect_opportunity(root=None, key=None) -> dict:
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": entry.get("state"),
        "selected": bool(entry.get("selected")),
        "job": copy.deepcopy(entry.get("job", {})),
        "match": copy.deepcopy(entry.get("match", {})),
        "jd_text": str(entry.get("jd_text") or ""),
        "jd_meta": copy.deepcopy(entry.get("jd_meta") or {}),
        "resume": copy.deepcopy(entry.get("resume", {})),
        "questions": copy.deepcopy(entry.get("questions", [])),
        "questions_reviewed": bool(entry.get("questions_reviewed")),
        "legal_confirmations": copy.deepcopy(entry.get("legal_confirmations", {})),
        "submission": copy.deepcopy(entry.get("submission", {})),
        "follow_up_note": str(entry.get("follow_up_note") or ""),
        "folder": entry.get("folder", ""),
        "history": copy.deepcopy(entry.get("history", [])),
        "created_at": entry.get("created_at", ""),
        "updated_at": entry.get("updated_at", ""),
    }


def _resolve_folder(entry: dict, root=None, today=None) -> Path:
    today = today or date.today()
    existing = entry.get("folder")
    if existing:
        path = Path(existing)
        if path.is_absolute() or path.exists():
            return path
        return profile_paths.current_dir(root) / path
    job = entry["job"]
    if job.get("folder"):
        path = Path(job["folder"])
        if path.is_absolute() or path.exists():
            return path
        return profile_paths.current_dir(root) / path
    return profile_paths.current_dir(root) / _folder_name(job, today)


def _write_job_artifacts(entry: dict, folder: Path, root=None) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    written = {}
    if entry.get("jd_text"):
        path = folder / "job-description.md"
        path.write_text(entry["jd_text"], encoding="utf-8", newline="\n")
        written["job_description"] = str(path)
    analysis_path = folder / "match-analysis.json"
    storage.write_json(analysis_path, entry.get("match", {}))
    written["match_analysis"] = str(analysis_path)
    return written


def select_opportunity(root=None, key=None, today=None) -> dict:
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    folder = _resolve_folder(entry, root, today)
    written = _write_job_artifacts(entry, folder, root)
    for other_key, other in state["opportunities"].items():
        other["selected"] = other_key == key
    state["active_job"] = key
    entry["folder"] = str(folder)
    entry["selected"] = True
    entry["updated_at"] = _now()
    save_workflow_state(state, root)
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": entry["state"],
        "folder": str(folder),
        "artifacts": written,
        "next_steps": [
            "review the full match analysis and tailoring brief",
            "prepare the tailored resume for this job folder",
            "review application questions and require explicit answer confirmation",
            "run submission review and obtain explicit human approval before submitting",
        ],
    }


def _tailoring_brief(entry: dict, evidence: dict) -> dict:
    result = entry.get("match", {})
    strong = list(result.get("strong_matching_qualifications", []))
    transferable = list(result.get("transferable_experience", []))
    gaps = list(dict.fromkeys([
        *result.get("missing_qualifications", []),
        *result.get("mandatory_requirement_gaps", []),
        *result.get("preferred_qualification_gaps", []),
    ]))
    return {
        "schema_version": 1,
        "workflow_key": entry.get("key"),
        "job": copy.deepcopy(entry.get("job", {})),
        "verified_evidence": {
            "skills": list(evidence.get("skills", [])),
            "titles": list(evidence.get("titles", [])),
            "employers": list(evidence.get("employers", [])),
            "education": list(evidence.get("education", [])),
            "certifications": list(evidence.get("certifications", [])),
            "projects": list(evidence.get("projects", [])),
            "terms": list(evidence.get("terms", [])),
            "domain_terms": list(evidence.get("domain_terms", [])),
        },
        "match": {key: result.get(key) for key in (
            "tier", "tier_label", "match_score", "status",
            *REVIEW_FIELDS,
        )},
        "recommendations": {
            "emphasize": [
                {"item": item, "basis": "matched directly to confirmed candidate evidence"}
                for item in strong
            ],
            "transferable": [
                {"item": item, "basis": "related confirmed candidate evidence; label clearly"}
                for item in transferable
            ],
            "do_not_add": [
                {"item": item, "basis": "no verified candidate evidence; do not claim this"}
                for item in gaps
            ],
        },
        "rules": [
            "Use only verified candidate evidence from the confirmed profile/master resume.",
            "Never add skills, accomplishments, responsibilities, or experience not present in "
            "verified evidence.",
            "Do not insert missing/preferred JD keywords to inflate the match score.",
            "Keep the original master resume unchanged; review generated PDFs before use.",
        ],
    }


_STRUCTURAL_CONFIG_KEYS = {
    "key", "folder", "job_id", "url", "company", "title", "location", "posted", "source",
}


def validate_tailoring_config(config: dict, evidence: dict) -> dict:
    """Reject technical terms in a tailoring config that have no verified candidate evidence."""
    if not isinstance(config, dict):
        return {"valid": False, "unsupported_terms": ["config must be a JSON object"]}
    strings = []

    def collect(value, key=None):
        if key in _STRUCTURAL_CONFIG_KEYS:
            return
        if isinstance(value, str):
            strings.append(value)
        elif isinstance(value, dict):
            for nested_key, nested in value.items():
                collect(nested, nested_key)
        elif isinstance(value, list):
            for nested in value:
                collect(nested)

    collect(config)
    text = "\n".join(strings)
    terms = list(dict.fromkeys(
        jd_analysis_service.terms_in(text, jd_analysis_service.TECH_TERMS)
        + jd_analysis_service.terms_in(text, jd_analysis_service.DOMAIN_TERMS)
    ))
    unsupported = sorted(term for term in terms
                         if not matching_service._has_term(evidence, term))
    return {"valid": not unsupported, "unsupported_terms": unsupported}


def _default_build_documents(folder: Path, root=None) -> dict:
    env = dict(os.environ)
    env["JOB_AGENT_PROFILE_DIR"] = str(profile_paths.profile_root(root))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        completed = subprocess.run(
            [sys.executable, "-B", str(BUILD_ALL), str(folder)],
            cwd=str(ROOT), env=env, capture_output=True, text=True, check=False, timeout=180,
        )
    except Exception as error:
        return {"ok": False, "error": f"resume build failed to start: {error}",
                "generated_files": []}
    files = sorted(str(path) for path in folder.glob("*.pdf"))
    if completed.returncode != 0:
        return {
            "ok": False,
            "error": (completed.stderr or completed.stdout or "resume build failed").strip()
            [-600:],
            "generated_files": files,
        }
    return {"ok": True, "generated_files": files,
            "stdout": completed.stdout.strip()[-400:]}


def _snapshot_generated_documents(entry: dict, folder: Path, root=None):
    """Preserve existing generated PDFs in a version folder before regeneration."""
    unique: list[Path] = []
    seen: set[str] = set()
    for candidate in _document_candidates(entry, folder, root):
        try:
            if not candidate.is_file() or candidate.name in seen:
                continue
        except OSError:
            continue
        seen.add(candidate.name)
        unique.append(candidate)
    if not unique:
        return None, []
    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    versions_dir = folder / "versions"
    archive = versions_dir / stamp
    suffix = 1
    while archive.exists():
        archive = versions_dir / f"{stamp}-{suffix}"
        suffix += 1
    try:
        archive.mkdir(parents=True, exist_ok=False)
    except OSError:
        return None, []
    pairs: list[tuple[Path, Path]] = []
    files: list[str] = []
    for source in unique:
        destination = archive / source.name
        try:
            shutil.copy2(source, destination)
        except OSError:
            continue
        pairs.append((source, destination))
        files.append(source.name)
    if not files:
        return None, []
    meta = {"version": archive.name, "archived_at": _now(), "files": files}
    return meta, pairs


def _restore_snapshot(pairs: list[tuple[Path, Path]]) -> None:
    for original, backup in pairs:
        try:
            if backup.is_file():
                original.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(backup, original)
        except OSError:
            pass


def prepare_resume(root=None, key=None, *, builder=None, render=True,
                   today=None) -> dict:
    """Prepare the selected job workspace and generate reviewed resume artifacts."""
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    if not entry.get("selected") and not entry.get("folder"):
        selected = select_opportunity(root, key, today=today)
        if not selected.get("ok"):
            return selected
        state = load_workflow_state(root)
        entry = state["opportunities"][key]
    if entry.get("match", {}).get("analysis_completeness") == "missing":
        return {"ok": False, "error": "full job description unavailable; attach JD before tailoring",
                "workflow_key": key, "workflow_state": entry.get("state")}
    evidence = evidence_service.load_candidate_evidence(root)
    if not evidence.get("usable"):
        return {"ok": False, "error": "confirmed profile has no usable evidence for tailoring",
                "workflow_key": key, "workflow_state": entry.get("state"),
                "candidate_warnings": evidence.get("warnings", [])}
    folder = _resolve_folder(entry, root, today)
    entry["folder"] = str(folder)
    artifacts = _write_job_artifacts(entry, folder, root)
    brief_path = folder / "tailoring-brief.json"
    storage.write_json(brief_path, _tailoring_brief(entry, evidence))
    artifacts["tailoring_brief"] = str(brief_path)
    entry["resume"]["brief"] = str(brief_path)
    config_path = folder / "tailoring.json"
    config = storage.read_json(config_path, default=None)
    if not isinstance(config, dict):
        state["opportunities"][key] = entry
        save_workflow_state(state, root)
        return {
            "ok": False,
            "status": "Needs tailoring config",
            "workflow_key": key,
            "workflow_state": entry.get("state"),
            "folder": str(folder),
            "artifacts": artifacts,
            "error": "no tailoring.json found in the job folder; create it from the verified "
                     "tailoring brief/master resume, then retry",
            "recovery": "Write tailoring.json from confirmed master-resume content only, then "
                        "rerun prepare-resume. No PDFs were generated and workflow state is kept.",
        }
    validation = validate_tailoring_config(config, evidence)
    if not validation["valid"]:
        entry["resume"]["last_error"] = \
            "unsupported tailoring terms: " + ", ".join(validation["unsupported_terms"])
        state["opportunities"][key] = entry
        save_workflow_state(state, root)
        return {
            "ok": False,
            "status": "Needs review",
            "workflow_key": key,
            "workflow_state": entry.get("state"),
            "folder": str(folder),
            "artifacts": artifacts,
            "error": "tailoring.json contains unsupported terms with no verified candidate "
                     "evidence",
            "unsupported_terms": validation["unsupported_terms"],
            "recovery": "Remove unsupported claims/keywords from tailoring.json; the match score "
                        "is computed from profile/JD evidence and must not be inflated.",
        }
    if not render:
        state["opportunities"][key] = entry
        save_workflow_state(state, root)
        return {
            "ok": True,
            "rendered": False,
            "status": "Tailoring brief ready",
            "workflow_key": key,
            "workflow_state": entry.get("state"),
            "folder": str(folder),
            "artifacts": artifacts,
            "requires_review": True,
            "next_steps": ["review the tailoring brief and tailoring.json",
                           "rerun prepare-resume without --no-render to generate PDFs"],
        }
    snapshot_meta, snapshot_pairs = _snapshot_generated_documents(entry, folder, root)
    if snapshot_meta:
        versions = entry.setdefault("resume", {}).setdefault("previous_versions", [])
        versions.append(snapshot_meta)
        entry["resume"]["previous_versions"] = versions[-10:]
    try:
        outcome = (builder or _default_build_documents)(folder, root)
    except Exception as error:
        outcome = {"ok": False, "error": str(error), "generated_files": []}
    if not isinstance(outcome, dict):
        outcome = {"ok": False, "error": "document builder returned an invalid result",
                   "generated_files": []}
    if not outcome.get("ok"):
        if snapshot_pairs:
            _restore_snapshot(snapshot_pairs)
        entry["resume"]["last_error"] = str(outcome.get("error", "document generation failed"))
        state["opportunities"][key] = entry
        save_workflow_state(state, root)
        return {
            "ok": False,
            "status": "Resume generation failed",
            "workflow_key": key,
            "workflow_state": entry.get("state"),
            "folder": str(folder),
            "artifacts": artifacts,
            "error": entry["resume"]["last_error"],
            "recovery": "Fix the reported generation issue and rerun prepare-resume; previous "
                        "workflow state and artifacts were preserved.",
        }
    generated = outcome.get("generated_files") or sorted(str(p) for p in folder.glob("*.pdf"))
    if not generated:
        if snapshot_pairs:
            _restore_snapshot(snapshot_pairs)
        entry["resume"]["last_error"] = "document builder reported success but generated no files"
        state["opportunities"][key] = entry
        save_workflow_state(state, root)
        return {
            "ok": False,
            "status": "Resume generation failed",
            "workflow_key": key,
            "workflow_state": entry.get("state"),
            "folder": str(folder),
            "artifacts": artifacts,
            "error": entry["resume"]["last_error"],
            "recovery": "Check the tailoring config/renderer and rerun prepare-resume; previous "
                        "workflow state was preserved.",
        }
    entry["resume"].update({
        "prepared": True,
        "reviewed": False,
        "generated_files": list(generated),
        "last_error": "",
        "prepared_at": _now(),
        "brief": str(brief_path),
        "rejected_at": "",
        "reject_note": "",
    })
    _transition(entry, STAGE_RESUME_PREPARED, "resume documents generated")
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {
        "ok": True,
        "status": STAGE_RESUME_PREPARED,
        "workflow_key": key,
        "workflow_state": entry["state"],
        "folder": str(folder),
        "artifacts": artifacts,
        "generated_files": entry["resume"]["generated_files"],
        "requires_review": True,
        "next_steps": [
            "review the generated resume/cover letter in the job folder and generated folders",
            "then explicitly approve the resume review with review-resume --approve",
            "review application questions before submission review",
        ],
    }


def approve_resume(root=None, key=None, approve=False, note="") -> dict:
    if not approve:
        return {"ok": False, "error": "explicit approval required: review the generated resume, "
                                      "then call with approve=True/--approve"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    if not entry.get("resume", {}).get("prepared"):
        return {"ok": False, "error": "no generated resume to review yet; run prepare-resume first"}
    entry["resume"]["reviewed"] = True
    entry["resume"]["reviewed_at"] = _now()
    entry["resume"]["review_note"] = str(note or "")
    entry["resume"]["invalidated_at"] = ""
    entry["resume"]["invalidated_reason"] = ""
    if entry.get("questions_reviewed"):
        _transition(entry, STAGE_QUESTIONS_REVIEWED, "resume and questions reviewed")
    entry["updated_at"] = _now()
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {"ok": True, "workflow_key": key, "workflow_state": entry["state"],
            "resume_reviewed": True,
            "generated_files": entry["resume"].get("generated_files", [])}


_TAILORING_EDITABLE_KEYS = (
    "summary", "skills", "project_order", "cover_paras", "cover_company", "cover_addr",
)
_TAILORING_STRUCTURAL_KEYS = {"key", "folder"}


def _clean_tailoring_config(config) -> tuple[dict | None, str]:
    if not isinstance(config, dict):
        return None, "tailoring config must be a JSON object"
    unknown = sorted(
        set(config) - set(_TAILORING_EDITABLE_KEYS) - _TAILORING_STRUCTURAL_KEYS
    )
    if unknown:
        return None, "unexpected tailoring fields: " + ", ".join(unknown)
    cleaned: dict = {}
    for key in ("summary", "cover_company", "cover_addr"):
        value = config.get(key, "")
        if value is None:
            value = ""
        if not isinstance(value, str):
            return None, f"{key} must be a string"
        cleaned[key] = value.strip()
    skills = config.get("skills", [])
    if skills is None:
        skills = []
    if not isinstance(skills, list):
        return None, "skills must be a list of [label, text] pairs"
    cleaned_skills = []
    for index, item in enumerate(skills):
        if isinstance(item, dict):
            label = item.get("label", item.get("name", ""))
            text = item.get("text", item.get("value", ""))
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            label, text = item
        else:
            return None, f"skills[{index}] must be a [label, text] pair"
        if not isinstance(label, str) or not isinstance(text, str):
            return None, f"skills[{index}] must contain text values"
        label = label.strip()
        text = text.strip()
        if not label and not text:
            continue
        if not label or not text:
            return None, f"skills[{index}] requires both a label and text"
        cleaned_skills.append([label, text])
    cleaned["skills"] = cleaned_skills
    for key in ("project_order", "cover_paras"):
        value = config.get(key, [])
        if value is None:
            value = []
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            return None, f"{key} must be a list of strings"
        cleaned[key] = [item.strip() for item in value if item.strip()]
    return cleaned, ""


def ensure_tailoring_brief(root=None, key=None, today=None) -> dict:
    """Write the job workspace + tailoring brief from verified evidence without needing config."""
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    if entry.get("match", {}).get("analysis_completeness") == "missing":
        return {"ok": False, "error": "full job description unavailable; attach JD before tailoring",
                "workflow_key": key, "workflow_state": entry.get("state")}
    evidence = evidence_service.load_candidate_evidence(root)
    if not evidence.get("usable"):
        return {"ok": False, "error": "confirmed profile has no usable evidence for tailoring",
                "workflow_key": key, "workflow_state": entry.get("state"),
                "candidate_warnings": evidence.get("warnings", [])}
    folder = _resolve_folder(entry, root, today)
    entry["folder"] = str(folder)
    artifacts = _write_job_artifacts(entry, folder, root)
    brief = _tailoring_brief(entry, evidence)
    brief_path = folder / "tailoring-brief.json"
    storage.write_json(brief_path, brief)
    artifacts["tailoring_brief"] = str(brief_path)
    resume = entry.setdefault("resume", {})
    resume["brief"] = str(brief_path)
    entry["updated_at"] = _now()
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": entry.get("state"),
        "status": "Tailoring brief ready",
        "brief": brief,
        "artifacts": artifacts,
    }


def save_tailoring_config(root=None, key=None, config=None, today=None) -> dict:
    """Validate a reviewable tailoring config against verified evidence and store tailoring.json."""
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    cleaned, error = _clean_tailoring_config(config)
    if cleaned is None:
        return {"ok": False, "error": error}
    evidence = evidence_service.load_candidate_evidence(root)
    validation = validate_tailoring_config(cleaned, evidence)
    if not validation["valid"]:
        return {
            "ok": False,
            "error": "tailoring contains unsupported terms with no verified candidate evidence: "
                     + ", ".join(validation["unsupported_terms"]),
            "unsupported_terms": validation["unsupported_terms"],
        }
    if not entry.get("selected") and not entry.get("folder"):
        selected = select_opportunity(root, key, today=today)
        if not selected.get("ok"):
            return selected
        state = load_workflow_state(root)
        entry = state["opportunities"][key]
    folder = _resolve_folder(entry, root, today)
    folder.mkdir(parents=True, exist_ok=True)
    payload = dict(cleaned)
    payload["key"] = folder.name
    payload["folder"] = folder.name
    storage.write_json(folder / "tailoring.json", payload)
    entry["folder"] = str(folder)
    entry["updated_at"] = _now()
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {"ok": True, "workflow_key": key, "config": payload, "validation": validation}


def reject_resume(root=None, key=None, note="") -> dict:
    """Return a generated resume to editing without approving it; keeps artifacts/config intact."""
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    submission = entry.get("submission") or {}
    if submission.get("approved") or submission.get("submitted") or entry.get("state") in (
            STAGE_SUBMITTED, STAGE_FOLLOW_UP):
        return {"ok": False,
                "error": "cannot reject a resume after submission approval or submission"}
    resume = entry.setdefault("resume", {})
    if not resume.get("prepared"):
        return {"ok": False, "error": "no generated resume to reject"}
    resume["prepared"] = False
    resume["reviewed"] = False
    resume["rejected_at"] = _now()
    resume["reject_note"] = str(note or "")
    if entry.get("state") in (STAGE_RESUME_PREPARED, STAGE_QUESTIONS_REVIEWED):
        _transition(entry, STAGE_READY_REVIEW, "generated resume rejected; returned to editing")
    entry["updated_at"] = _now()
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": entry.get("state"),
        "resume_reviewed": False,
        "rejected_at": resume["rejected_at"],
    }


def _safe_document_name(value) -> str | None:
    name = str(value or "").strip()
    if not name or name != Path(name).name or "/" in name or "\\" in name:
        return None
    if name in (".", "..") or "\x00" in name or ".." in name:
        return None
    if Path(name).suffix.lower() != ".pdf":
        return None
    return name


def _inside_roots(path: Path, roots: list[Path]) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    for root in roots:
        try:
            root_resolved = Path(root).resolve()
        except OSError:
            continue
        if resolved == root_resolved or root_resolved in resolved.parents:
            return True
    return False


def _allowed_document_roots(root=None) -> list[Path]:
    return [
        profile_paths.current_dir(root),
        profile_paths.archive_dir(root),
        profile_paths.generated_resumes(root),
        profile_paths.generated_cover_letters(root),
    ]


def _document_candidates(entry: dict, folder: Path, root=None) -> list[Path]:
    out: list[Path] = []
    folder_name = folder.name
    for base in (folder,
                 profile_paths.generated_resumes(root) / folder_name,
                 profile_paths.generated_cover_letters(root) / folder_name):
        if base.is_dir():
            try:
                out.extend(sorted(base.glob("*.pdf")))
            except OSError:
                pass
    for raw in (entry.get("resume") or {}).get("generated_files") or []:
        if isinstance(raw, str) and raw.strip():
            out.append(Path(raw))
    return out


def generated_documents(root=None, key=None, today=None) -> dict:
    """Safe metadata for the generated resume/cover-letter PDFs tied to one opportunity."""
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    folder = _resolve_folder(entry, root, today)
    roots = _allowed_document_roots(root)
    docs: dict[str, dict] = {}
    for candidate in _document_candidates(entry, folder, root):
        name = _safe_document_name(candidate.name)
        if not name or name in docs:
            continue
        if not _inside_roots(candidate, roots) or not candidate.is_file():
            continue
        kind = "Cover letter" if "cover" in name.lower() else "Resume"
        try:
            size = candidate.stat().st_size
            updated = datetime.fromtimestamp(candidate.stat().st_mtime).astimezone().isoformat(
                timespec="seconds"
            )
        except OSError:
            size = 0
            updated = ""
        docs[name] = {"name": name, "kind": kind, "available": True,
                      "size_bytes": size, "updated_at": updated}
    resume = entry.get("resume") or {}
    return {
        "ok": True,
        "workflow_key": key,
        "documents": sorted(docs.values(),
                            key=lambda item: (0 if item["kind"] == "Resume" else 1,
                                              item["name"])),
        "resume": {
            "prepared": bool(resume.get("prepared")),
            "reviewed": bool(resume.get("reviewed")),
            "prepared_at": resume.get("prepared_at", ""),
            "reviewed_at": resume.get("reviewed_at", ""),
            "review_note": resume.get("review_note", ""),
            "rejected_at": resume.get("rejected_at", ""),
            "reject_note": resume.get("reject_note", ""),
            "invalidated_at": resume.get("invalidated_at", ""),
            "invalidated_reason": resume.get("invalidated_reason", ""),
            "previous_versions": copy.deepcopy(resume.get("previous_versions", [])),
            "last_error": str(resume.get("last_error") or ""),
            "requires_review": bool(resume.get("prepared") and not resume.get("reviewed")),
            "has_brief": bool((folder / "tailoring-brief.json").is_file()),
            "has_config": bool((folder / "tailoring.json").is_file()),
        },
    }


def resolve_document(root=None, key=None, name=None, today=None) -> dict:
    """Resolve one generated PDF by safe basename under approved profile directories."""
    safe_name = _safe_document_name(name)
    if not safe_name:
        return {"ok": False, "error": "invalid document name"}
    info = generated_documents(root, key, today)
    if not info.get("ok"):
        return info
    if safe_name not in {document["name"] for document in info["documents"]}:
        return {"ok": False, "error": "document not found"}
    state = load_workflow_state(root)
    entry = state["opportunities"][key]
    folder = _resolve_folder(entry, root, today)
    roots = _allowed_document_roots(root)
    for candidate in _document_candidates(entry, folder, root):
        if candidate.name != safe_name:
            continue
        if not _inside_roots(candidate, roots) or not candidate.is_file():
            continue
        kind = "Cover letter" if "cover" in safe_name.lower() else "Resume"
        return {"ok": True, "name": safe_name, "kind": kind, "path": str(candidate)}
    return {"ok": False, "error": "document not available"}


def tailoring_workspace(root=None, key=None, today=None) -> dict:
    """Reviewable tailoring state (brief, config, validation, generated docs) with no raw paths."""
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    folder = _resolve_folder(entry, root, today)
    brief = storage.read_json(folder / "tailoring-brief.json", default=None)
    if not isinstance(brief, dict):
        brief = None
    config = storage.read_json(folder / "tailoring.json", default=None)
    if not isinstance(config, dict):
        config = None
    evidence = evidence_service.load_candidate_evidence(root)
    validation = validate_tailoring_config(config, evidence) if config is not None else None
    base = storage.read_json(profile_paths.tailoring_base(root), default=None)
    project_keys = sorted(base["PROJECTS"].keys()) if (
        isinstance(base, dict) and isinstance(base.get("PROJECTS"), dict)
    ) else []
    docs_info = generated_documents(root, key, today)
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": entry.get("state"),
        "job": copy.deepcopy(entry.get("job", {})),
        "brief": brief,
        "config": config,
        "config_validation": validation,
        "project_keys": project_keys,
        "tailoring_base_present": isinstance(base, dict),
        "documents": docs_info.get("documents", []) if docs_info.get("ok") else [],
        "resume": docs_info.get("resume", {}) if docs_info.get("ok") else {},
    }


def _question_record(entry: dict, question: str) -> dict | None:
    for record in entry.get("questions", []):
        if record.get("question") == question:
            return record
    return None


def _upsert_question(entry: dict, question: str, update: dict) -> dict:
    record = _question_record(entry, question)
    if record is None:
        record = {"question": question, "created_at": _now()}
        entry.setdefault("questions", []).append(record)
    if record.get("confirmed_for_job") and update.get("status") not in (
            "confirmed_for_job", "approved"):
        # Do not silently downgrade an already explicitly confirmed per-job question.
        for key, value in update.items():
            record.setdefault(key, value)
    else:
        record.update(update)
    record["updated_at"] = _now()
    entry["questions_reviewed"] = False
    return record


def review_question(root=None, key=None, question="", min_relevance=0.75) -> dict:
    """Search the Answer Bank and return a proposal or need for user input (never auto-guesses)."""
    question = str(question or "").strip()
    if not question:
        return {"ok": False, "error": "question is required"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    existing = _question_record(entry, question)
    if existing and existing.get("confirmed_for_job"):
        return {"ok": True, "job_key": key, "question": question,
                "status": existing.get("status", "confirmed_for_job"),
                "proposed_answer": existing.get("proposed_answer") or existing.get("answer"),
                "source": existing.get("source", {"type": "per_use_confirmation"}),
                "requires_user_confirmation": False, "auto_reusable": False,
                "confirmed_for_job": True, "record": copy.deepcopy(existing),
                "message": "this question already has explicit per-job confirmation"}

    sensitive = privacy.is_sensitive_question(question)
    matches = banks.find_similar(question, limit=5, root=root)
    approved_all = [m for m in matches if m.get("status") == "approved"]
    approved_relevant = [m for m in approved_all if m.get("score", 0) >= min_relevance]
    response = {
        "ok": True,
        "job_key": key,
        "question": question,
        "sensitive": sensitive,
        "min_relevance": min_relevance,
        "requires_user_confirmation": True,
        "auto_reusable": False,
    }
    if sensitive:
        restricted = [m for m in matches if m.get("status") == "restricted"]
        proposed = restricted[0] if restricted else None
        status = "restricted"
        update = {
            "status": status,
            "proposed_answer": proposed.get("answer") if proposed else None,
            "source": ({"type": "answer_bank", "question": proposed.get("question"),
                        "status": "restricted", "score": proposed.get("score")}
                       if proposed else {"type": "user_input", "status": "required"}),
            "requires_user_confirmation": True,
            "auto_reusable": False,
            "sensitive": True,
            "reason": "legal/immigration/sensitive question requires explicit per-use confirmation",
        }
        message = ("restricted/legal question: ask the user and confirm explicitly for this job; "
                   "never auto-answer or infer eligibility")
    elif approved_relevant:
        match = approved_relevant[0]
        status = "approved"
        update = {
            "status": status,
            "proposed_answer": match.get("answer"),
            "source": {"type": "answer_bank", "question": match.get("question"),
                       "status": "approved", "score": match.get("score")},
            "requires_user_confirmation": False,
            "auto_reusable": True,
            "sensitive": False,
            "reason": "relevantly matching approved answer",
        }
        message = "approved answer found; show this answer and source to the user"
    else:
        candidate = matches[0] if matches else None
        if candidate and candidate.get("status") == "approved":
            status = "needs_confirmation"
            reason = f"approved answer score {candidate.get('score')} is below relevance " \
                     f"threshold {min_relevance}; ask before reuse"
        elif candidate:
            status = "needs_confirmation"
            reason = "candidate answer is not approved; ask the user before reuse"
        else:
            status = "new_question"
            reason = "no sufficiently relevant approved answer; ask the user for input"
        update = {
            "status": status,
            "proposed_answer": candidate.get("answer") if candidate else None,
            "source": ({"type": "answer_bank", "question": candidate.get("question"),
                        "status": candidate.get("status"), "score": candidate.get("score")}
                       if candidate else {"type": "user_input", "status": "required"}),
            "requires_user_confirmation": True,
            "auto_reusable": False,
            "sensitive": False,
            "reason": reason,
        }
        message = reason
    record = _upsert_question(entry, question, update)
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    response.update({
        "status": update["status"],
        "proposed_answer": update["proposed_answer"],
        "source": update["source"],
        "requires_user_confirmation": update["requires_user_confirmation"],
        "auto_reusable": update["auto_reusable"],
        "message": message,
        "record": copy.deepcopy(record),
    })
    return response


def save_question_answer(root=None, key=None, question="", answer="", approve=False) -> dict:
    question = str(question or "").strip()
    answer = str(answer or "").strip()
    if not question or not answer:
        return {"ok": False, "error": "question and answer must not be empty"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    sensitive = privacy.is_sensitive_question(question)
    bank_result = banks.confirm_new_answer(
        question, answer, approve=bool(approve) and not sensitive, root=root
    )
    if not bank_result.get("ok"):
        return bank_result
    if sensitive:
        status = "restricted"
        update = {
            "status": status,
            "proposed_answer": answer,
            "source": {"type": "user", "status": "restricted", "question": question},
            "requires_user_confirmation": True,
            "auto_reusable": False,
            "sensitive": True,
            "confirmed_for_job": False,
            "reason": "legal/immigration/sensitive answer saved as restricted; explicit "
                      "per-use confirmation still required",
        }
    elif bank_result.get("status") == "approved":
        status = "approved"
        update = {
            "status": status,
            "proposed_answer": answer,
            "source": {"type": "user", "status": "approved", "question": question},
            "requires_user_confirmation": False,
            "auto_reusable": True,
            "sensitive": False,
            "confirmed_for_job": True,
            "reason": "user provided and explicitly approved this answer",
        }
    else:
        status = "needs_review"
        update = {
            "status": status,
            "proposed_answer": answer,
            "source": {"type": "user", "status": "needs_review", "question": question},
            "requires_user_confirmation": True,
            "auto_reusable": False,
            "sensitive": False,
            "confirmed_for_job": False,
            "reason": "new/edited answer saved as needs_review until explicitly approved",
        }
    record = _upsert_question(entry, question, update)
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {
        "ok": True,
        "job_key": key,
        "question": question,
        "answer": answer,
        "answer_bank": bank_result,
        "status": status,
        "requires_user_confirmation": update["requires_user_confirmation"],
        "auto_reusable": update["auto_reusable"],
        "record": copy.deepcopy(record),
    }


def confirm_question_for_job(root=None, key=None, question="", approve=False,
                             answer=None) -> dict:
    """Explicit per-use confirmation, required especially for restricted/legal questions."""
    question = str(question or "").strip()
    if not approve:
        return {"ok": False, "error": "explicit confirmation required for this question"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    answer_text = str(answer).strip() if isinstance(answer, str) and answer.strip() else None
    if answer_text is None:
        matches = banks.find_similar(question, limit=5, root=root)
        exact = next((m for m in matches if m.get("question") == question), None)
        candidate = exact or (matches[0] if matches else None)
        if candidate:
            answer_text = candidate.get("answer")
    if not answer_text:
        return {"ok": False, "error": "an answer is required before confirming this question"}
    sensitive = privacy.is_sensitive_question(question)
    if sensitive:
        matches = banks.find_similar(question, limit=5, root=root)
        if not any(m.get("question") == question and m.get("answer") == answer_text
                   for m in matches):
            banks.confirm_new_answer(question, answer_text, approve=False, root=root)
        record = _upsert_question(entry, question, {
            "status": "confirmed_for_job",
            "proposed_answer": answer_text,
            "source": {"type": "per_use_confirmation", "question": question,
                       "status": "restricted"},
            "requires_user_confirmation": False,
            "auto_reusable": False,
            "sensitive": True,
            "confirmed_for_job": True,
            "confirmed_at": _now(),
            "reason": "explicit per-use confirmation recorded for this application only",
        })
        state["opportunities"][key] = entry
        save_workflow_state(state, root)
        return {"ok": True, "job_key": key, "question": question, "status": "confirmed_for_job",
                "answer": answer_text, "answer_bank_status": "restricted",
                "requires_user_confirmation": False, "record": copy.deepcopy(record)}
    # Non-sensitive explicit confirmation: save/approve in the Answer Bank only with approve=True.
    bank_result = banks.confirm_new_answer(question, answer_text, approve=True, root=root)
    if not bank_result.get("ok"):
        return bank_result
    status = "approved" if bank_result.get("status") == "approved" else "needs_review"
    record = _upsert_question(entry, question, {
        "status": status,
        "proposed_answer": answer_text,
        "source": {"type": "user", "status": bank_result.get("status"),
                   "question": question},
        "requires_user_confirmation": status != "approved",
        "auto_reusable": status == "approved",
        "confirmed_for_job": status == "approved",
        "confirmed_at": _now(),
    })
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {"ok": True, "job_key": key, "question": question, "status": status,
            "answer": answer_text, "answer_bank_status": bank_result.get("status"),
            "requires_user_confirmation": status != "approved",
            "record": copy.deepcopy(record)}


def approve_question_answer(root=None, key=None, question="", approve=True) -> dict:
    question = str(question or "").strip()
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    result = (banks.approve_answer(question, root=root) if approve
              else banks.revoke_approval(question, root=root))
    if not result.get("ok"):
        return result
    status = result.get("status", "approved" if approve else "needs_review")
    record = _upsert_question(entry, question, {
        "status": status,
        "requires_user_confirmation": status != "approved",
        "auto_reusable": status == "approved",
        "confirmed_for_job": status == "approved",
    })
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {"ok": True, "job_key": key, "question": question, "status": status,
            "answer_bank": result, "record": copy.deepcopy(record)}


def edit_question_answer(root=None, key=None, question="", answer="") -> dict:
    question = str(question or "").strip()
    answer = str(answer or "").strip()
    if not question or not answer:
        return {"ok": False, "error": "question and answer must not be empty"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    result = banks.update_answer(question, answer, root=root)
    if not result.get("ok"):
        return result
    status = result.get("status", "needs_review")
    record = _upsert_question(entry, question, {
        "status": status,
        "proposed_answer": answer,
        "source": {"type": "user", "status": status, "question": question},
        "requires_user_confirmation": True,
        "auto_reusable": False,
        "confirmed_for_job": False,
    })
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {"ok": True, "job_key": key, "question": question, "answer": answer,
            "status": status, "answer_bank": result, "record": copy.deepcopy(record)}


def mark_questions_reviewed(root=None, key=None, confirm=False) -> dict:
    if not confirm:
        return {"ok": False, "error": "explicit confirmation required to mark questions reviewed"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blockers = []
    for record in entry.get("questions", []):
        if record.get("requires_user_confirmation") and not record.get("confirmed_for_job") \
                and record.get("status") != "approved":
            blockers.append(record.get("question", ""))
    if blockers:
        return {"ok": False, "error": "unresolved questions require explicit confirmation",
                "blockers": blockers, "questions": copy.deepcopy(entry["questions"])}
    entry["questions_reviewed"] = True
    entry["questions_reviewed_at"] = _now()
    if entry.get("resume", {}).get("reviewed"):
        _transition(entry, STAGE_QUESTIONS_REVIEWED, "application questions reviewed")
    else:
        entry["updated_at"] = _now()
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {"ok": True, "workflow_key": key, "workflow_state": entry["state"],
            "questions_reviewed": True,
            "resume_reviewed": bool(entry.get("resume", {}).get("reviewed")),
            "next_steps": [] if entry.get("resume", {}).get("reviewed")
            else ["review/approve the generated resume before submission review"]}


def confirm_legal_constraint(root=None, key=None, category="", approve=False, note="") -> dict:
    if not approve:
        return {"ok": False, "error": "explicit user confirmation required for legal/eligibility "
                                      "constraint"}
    category = str(category or "").strip()
    if not category:
        return {"ok": False, "error": "constraint category is required"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    entry.setdefault("legal_confirmations", {})[category] = {
        "confirmed": True, "at": _now(), "note": str(note or ""),
    }
    entry["updated_at"] = _now()
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {"ok": True, "workflow_key": key, "category": category,
            "confirmed": True, "state": entry["state"]}


def _submission_blockers(entry: dict, root=None) -> list[str]:
    blockers = []
    match = entry.get("match") or {}
    if match.get("analysis_completeness") == "missing":
        blockers.append("full job description unavailable; analysis incomplete")
    elif match.get("tier") is None:
        blockers.append("job match analysis is incomplete; finish profile/JD evaluation")
        if match.get("hard_constraint"):
            blockers.append("hard constraint or explicit exclusion applies")
    if match.get("hard_constraint"):
        if "hard constraint or explicit exclusion applies" not in blockers:
            blockers.append("hard constraint or explicit exclusion applies")
    resume = entry.get("resume") or {}
    if not resume.get("prepared"):
        blockers.append("resume has not been prepared")
    elif not resume.get("reviewed"):
        blockers.append("resume has not been reviewed and explicitly approved by the user")
    if not entry.get("questions_reviewed"):
        blockers.append("application questions have not been marked reviewed")
    for record in entry.get("questions", []):
        if record.get("requires_user_confirmation") and not record.get("confirmed_for_job") \
                and record.get("status") != "approved":
            blockers.append(f"question requires explicit confirmation: {record.get('question')}")
    confirmed = entry.get("legal_confirmations") or {}
    for item in match.get("constraint_evaluations", []):
        if item.get("status") == "needs_confirmation" and item.get("category") not in confirmed:
            blockers.append("legal/eligibility confirmation required: " +
                            str(item.get("requirement", item.get("category"))))
    if match.get("items_requiring_confirmation"):
        # Non-legal items requiring confirmation must be acknowledged through explicit legal/
        # question confirmation or resolved before submission; list them clearly.
        for item in match.get("items_requiring_confirmation", []):
            if item not in blockers and not any(
                    record.get("question") == item and record.get("requires_user_confirmation")
                    for record in entry.get("questions", [])):
                # Only block on explicit legal constraints above; other items are advisory in
                # the summary unless they are legal constraints.
                pass
    try:
        duplicate = _duplicate_info(entry.get("job", {}), root,
                                    ignore_folder=entry.get("folder"))
        if duplicate.get("duplicate"):
            blockers.append(f"already recorded as applied ({duplicate.get('source')})")
    except Exception:
        pass
    return blockers


def submission_review(root=None, key=None) -> dict:
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blockers = _submission_blockers(entry, root)
    ready = not blockers
    if ready and entry.get("state") not in (STAGE_SUBMITTED, STAGE_FOLLOW_UP):
        if entry.get("state") != STAGE_READY_SUBMISSION:
            _transition(entry, STAGE_READY_SUBMISSION, "submission review passed")
            state["opportunities"][key] = entry
            save_workflow_state(state, root)
    submission = entry.get("submission", {})
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": entry.get("state"),
        "ready_for_submission": ready,
        "blockers": blockers,
        "requires_human_approval": True,
        "human_approved": bool(submission.get("approved")),
        "approved_at": submission.get("approved_at", ""),
        "automatic_submission": False,
        "presubmit_required": True,
        "submit_allowed": bool(ready and submission.get("approved")),
        "job": copy.deepcopy(entry.get("job", {})),
        "folder": entry.get("folder", ""),
        "resume": copy.deepcopy(entry.get("resume", {})),
        "questions": copy.deepcopy(entry.get("questions", [])),
        "legal_confirmations": copy.deepcopy(entry.get("legal_confirmations", {})),
        "submission": copy.deepcopy(submission),
        "summary": {
            "title": entry.get("job", {}).get("title", ""),
            "company": entry.get("job", {}).get("company", ""),
            "location": entry.get("job", {}).get("location", ""),
            "url": entry.get("job", {}).get("url", ""),
            "tier": entry.get("match", {}).get("tier"),
            "score": entry.get("match", {}).get("match_score"),
            "generated_files": list(entry.get("resume", {}).get("generated_files", [])),
        },
        "next_steps": (["show this summary to the user and obtain explicit approval with "
                        "approve-submission --approve"] if ready and not submission.get("approved")
                       else ["resolve blockers before requesting approval"] if not ready
                       else ["user submits in the visible browser only after existing presubmit "
                             "guards pass, then record-submission --confirm"]),
    }


def approve_submission(root=None, key=None, approve=False, note="") -> dict:
    if not approve:
        return {"ok": False, "error": "explicit human approval required before submission"}
    review = submission_review(root, key)
    if not review.get("ok"):
        return review
    if not review.get("ready_for_submission"):
        return {"ok": False, "error": "submission is not ready; resolve blockers first",
                "workflow_key": key, "blockers": review.get("blockers", []),
                "requires_human_approval": True}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    submission = entry.setdefault("submission", {})
    submission.update({
        "approved": True,
        "approved_at": _now(),
        "approval_note": str(note or ""),
    })
    entry["updated_at"] = _now()
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": entry.get("state"),
        "human_approved": True,
        "approved_at": submission["approved_at"],
        "automatic_submission": False,
        "next_steps": ["user completes submission manually in the visible browser after "
                       "existing presubmit/guard checks pass; then record-submission --confirm"],
    }


def _sync_tracker_for_submission(entry: dict, root=None, note="") -> dict:
    submission = entry.setdefault("submission", {})
    if submission.get("tracker_recorded"):
        return {"ok": True, "status": "already_recorded", "tracker_recorded": True}
    job = entry.get("job", {})
    try:
        existing = tracker_service.has_applied(
            job.get("company", ""), job_id=job.get("job_id"), url=job.get("url"),
            title=job.get("title"), root=root,
        )
        if existing.get("applied"):
            submission["tracker_recorded"] = True
            submission["tracker_error"] = ""
            return {"ok": True, "status": "duplicate", "applied": True,
                    "duplicate": True, "existing": existing}
        if existing.get("tracker_missing"):
            error = "tracker workbook is missing; workflow state preserved"
            submission["tracker_error"] = error
            return {"ok": False, "status": "Missing", "error": error}
        added = tracker_service.add_application(
            job.get("company", ""), job.get("title", ""), root=root,
            job_id=job.get("job_id") or None, url=job.get("url") or None,
            location=job.get("location") or None,
            posted=job.get("posted") or None, status="Applied",
            match=entry.get("match", {}).get("match_score"),
            notes=str(note or "") or None,
        )
        if added.get("ok"):
            submission["tracker_recorded"] = True
            submission["tracker_error"] = ""
            return added
        submission["tracker_error"] = str(added.get("error", "tracker update failed"))
        return added
    except Exception as error:
        submission["tracker_error"] = str(error)
        return {"ok": False, "status": "error", "error": str(error)}


def record_submission(root=None, key=None, confirm=False, confirmation_file=None,
                      note="") -> dict:
    if not confirm:
        return {"ok": False, "error": "explicit confirmation required to record submission"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    submission = entry.setdefault("submission", {})
    if not submission.get("approved"):
        return {"ok": False,
                "error": "human approval is required before submission can be recorded",
                "requires_human_approval": True, "workflow_state": entry.get("state")}
    if entry.get("state") in (STAGE_SUBMITTED, STAGE_FOLLOW_UP):
        tracker_result = _sync_tracker_for_submission(entry, root, note)
        state["opportunities"][key] = entry
        save_workflow_state(state, root)
        return {"ok": True, "workflow_key": key, "workflow_state": entry.get("state"),
                "already_recorded": True, "tracker": tracker_result,
                "tracker_recorded": bool(submission.get("tracker_recorded")),
                "tracker_warning": submission.get("tracker_error", ""),
                "message": "submission was already recorded; no duplicate tracker entry created"}
    if confirmation_file is not None:
        path = Path(confirmation_file)
        if not path.is_file():
            return {"ok": False, "error": f"confirmation file not found: {confirmation_file}",
                    "workflow_state": entry.get("state")}
        submission["confirmation_file"] = str(path)
    tracker_result = _sync_tracker_for_submission(entry, root, note)
    submission.update({
        "submitted": True,
        "submitted_at": _now(),
        "note": str(note or ""),
    })
    _transition(entry, STAGE_SUBMITTED, "user recorded submission")
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": entry["state"],
        "submitted_by_user": True,
        "tracker": tracker_result,
        "tracker_recorded": bool(submission.get("tracker_recorded")),
        "tracker_warning": submission.get("tracker_error", ""),
        "recovery": ("Start the tracker with onboarding tracker-init or tracker.py init, then "
                     "record-submission again to sync; workflow state is preserved."
                     if not submission.get("tracker_recorded") else ""),
    }


def follow_up(root=None, key=None, note="") -> dict:
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    entry["follow_up_note"] = str(note or "")
    _transition(entry, STAGE_FOLLOW_UP, "follow-up/completed")
    entry["updated_at"] = _now()
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {"ok": True, "workflow_key": key, "workflow_state": entry["state"],
            "note": str(note or "")}


def workflow_status(root=None) -> dict:
    state = load_workflow_state(root)
    items = []
    for key in state["order"]:
        entry = state["opportunities"].get(key, {})
        items.append({
            "workflow_key": key,
            "title": entry.get("job", {}).get("title", ""),
            "company": entry.get("job", {}).get("company", ""),
            "url": entry.get("job", {}).get("url", ""),
            "tier": entry.get("match", {}).get("tier"),
            "state": entry.get("state"),
            "selected": bool(entry.get("selected")),
            "resume_prepared": bool(entry.get("resume", {}).get("prepared")),
            "resume_reviewed": bool(entry.get("resume", {}).get("reviewed")),
            "questions_reviewed": bool(entry.get("questions_reviewed")),
            "human_approved": bool(entry.get("submission", {}).get("approved")),
            "submitted": bool(entry.get("submission", {}).get("submitted")),
        })
    return {"ok": True, "profile_root": str(profile_paths.profile_root(root)),
            "active_job": state.get("active_job"), "opportunities": items}
