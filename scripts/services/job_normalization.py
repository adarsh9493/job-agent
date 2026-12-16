"""Shared normalization, identity, and freshness helpers for discovered job records.

Pure helpers used by the scanner adapter layer, workflow orchestration, and UI API so company
names, titles, URLs, dates, and duplicate identities are interpreted consistently. Nothing here
invents missing data: unknown dates remain empty and invalid URL schemes are stripped.
"""
from __future__ import annotations

import html
import re
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))

_TRACKING_PARAMS = {
    "gclid", "fbclid", "msclkid", "mc_cid", "mc_eid", "igshid", "li_fat_id",
}
_IDENTITY_QUERY_KEYS = {
    "id", "jid", "job", "jobid", "ghjid", "req", "reqid", "requisition",
    "requisitionid", "jobrequisitionid", "posting", "postingid", "position",
    "positionid", "vacancy", "vacancyid", "jobpostingid",
}
_GENERIC_PATH_SEGMENTS = {
    "", "careers", "career", "jobs", "job", "openings", "opening", "positions",
    "position", "search", "search-jobs", "job-search", "jobsearch", "opportunities",
    "opportunity", "vacancies", "vacancy", "apply", "application", "applications",
    "join-us", "joinus", "work-with-us", "company", "companies", "current-openings",
    "currentopenings", "all-jobs", "alljobs", "job-listings", "joblistings",
    "results", "home", "en", "us", "en-us", "en_us", "de", "fr", "es", "ca",
    "uk", "au", "details", "detail", "share", "view", "listing", "listings",
}
_TRAILING_ACTION_SEGMENTS = {"apply", "application", "details", "detail", "view", "share"}


def clean_text(value) -> str:
    """Trim, unescape HTML entities, and collapse whitespace without inventing content."""
    if value is None:
        return ""
    text = html.unescape(str(value))
    return re.sub(r"\s+", " ", text).strip()


def clean_url(value) -> str:
    text = clean_text(value)
    if text.startswith("//"):
        text = "https:" + text
    return text


def company_key(name) -> str:
    """Canonical company key using the existing sweep alias map when available."""
    cleaned = clean_text(name)
    try:
        from sweep import key as sweep_key
        return sweep_key(cleaned)
    except Exception:
        return re.sub(r"[^a-z0-9]", "", cleaned.lower())


def _valid_http_url(text: str):
    try:
        parsed = urlsplit(text)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return None, None
    if parsed.scheme.lower() not in ("http", "https") or not hostname:
        return None, None
    return parsed, port


def canonical_url(value) -> str:
    """Normalize a URL for equality checks only (original URLs remain unchanged for display).

    The fragment is preserved because hash-routed career sites can encode the job identity there.
    Only unambiguous marketing tracking parameters are removed; identity-bearing query parameters
    are kept and sorted.
    """
    text = clean_url(value)
    if not text:
        return ""
    parsed, port = _valid_http_url(text)
    if parsed is None:
        return ""
    host = parsed.hostname.lower()
    if host.startswith("www."):
        host = host[4:]
    scheme = parsed.scheme.lower()
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        host = f"{host}:{port}"
    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/")
    pairs = []
    for key, val in parse_qsl(parsed.query, keep_blank_values=True):
        lowered = key.lower()
        if lowered.startswith("utm_") or lowered in _TRACKING_PARAMS:
            continue
        pairs.append((key, val))
    pairs.sort()
    query = urlencode(pairs)
    suffix = f"?{query}" if query else ""
    fragment = (parsed.fragment or "").strip()
    fragment_part = f"#{fragment}" if fragment else ""
    return f"{host}{path}{suffix}{fragment_part}"


def is_specific_job_url(value) -> bool:
    """Return True only when a URL appears to identify one specific posting.

    Generic careers/listing URLs (for example ``/careers`` or ``/<company>/jobs``) and pagination
    or search-only query URLs are not specific enough to merge two jobs. Meaningful fragments and
    identity query parameters are retained as specificity signals.
    """
    text = clean_url(value)
    if not text:
        return False
    parsed, _ = _valid_http_url(text)
    if parsed is None:
        return False
    fragment = (parsed.fragment or "").strip().lower()
    if fragment and fragment not in {"top", "apply", "content", "main"}:
        return True
    for key, val in parse_qsl(parsed.query, keep_blank_values=True):
        normalized_key = re.sub(r"[^a-z0-9]", "", key.lower())
        if normalized_key in _IDENTITY_QUERY_KEYS and str(val or "").strip():
            return True
    segments = [segment.lower() for segment in parsed.path.split("/") if segment]
    while segments and segments[-1] in _TRAILING_ACTION_SEGMENTS:
        segments.pop()
    if not segments:
        return False
    return segments[-1] not in _GENERIC_PATH_SEGMENTS


def normalized_job_id(value) -> str:
    return re.sub(r"[^a-z0-9]", "", clean_text(value).lower())


def normalized_title(value) -> str:
    return clean_text(value).lower()


def normalized_location(value) -> str:
    return clean_text(value).lower()


def _safe_slash_date(text: str) -> str:
    """Parse slash dates only when unambiguous (ISO year-first or one component > 12)."""
    parts = [part.strip() for part in text.split("/")]
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        return ""
    first, second, third = parts
    try:
        if len(first) == 4:
            year, month, day = int(first), int(second), int(third)
        elif len(third) == 4:
            a, b, year = int(first), int(second), int(third)
            if a > 12 and b <= 12:
                day, month = a, b
            elif b > 12 and a <= 12:
                month, day = a, b
            else:
                # Both components could be a month (for example 03/04/2026): ambiguous.
                return ""
        else:
            return ""
        return date(year, month, day).isoformat()
    except ValueError:
        return ""


def normalize_date(value) -> str:
    """Return YYYY-MM-DD for a recognized unambiguous date, otherwise empty (never guessed)."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = clean_text(value)
    if not text:
        return ""
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        pass
    if "/" in text:
        return _safe_slash_date(text)
    for fmt in ("%d %b %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(text[:32], fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def normalize_posting(raw, *, company=None, source=None) -> tuple[dict | None, list[str]]:
    """Normalize one posting dict; return (cleaned, problems). Never raises on bad records.

    Problems: ``not_object``, ``missing_title``, ``invalid_url``, ``missing_url``,
    ``invalid_posted_date``. Invalid non-empty URLs are removed so they cannot be exposed as
    unsafe links; missing URLs are preserved as empty and counted separately.
    """
    if not isinstance(raw, dict):
        return None, ["not_object"]
    problems: list[str] = []
    cleaned = dict(raw)
    title = clean_text(raw.get("title"))
    if not title:
        problems.append("missing_title")
    company_name = clean_text(company if company is not None else raw.get("company"))
    source_name = clean_text(source if source is not None else raw.get("source"))
    raw_url = clean_url(raw.get("url"))
    url = raw_url
    if raw_url:
        parsed, _ = _valid_http_url(raw_url)
        if parsed is None:
            problems.append("invalid_url")
            url = ""
    else:
        problems.append("missing_url")
    raw_posted = raw.get("posted")
    posted = normalize_date(raw_posted)
    if raw_posted not in (None, "") and not posted:
        problems.append("invalid_posted_date")
    cleaned.update({
        "title": title,
        "company": company_name,
        "location": clean_text(raw.get("location")),
        "url": url,
        "job_id": clean_text(raw.get("job_id")),
        "posted": posted,
        "source": source_name,
    })
    return cleaned, sorted(set(problems))


def identity_match_kind(job_a: dict, job_b: dict) -> str:
    """Return how two records safely identify the same job, or '' when they must not merge.

    Reliable source job IDs take priority. Conflicting reliable IDs never merge. URL matches require
    a sufficiently specific URL (not a shared generic careers/listing URL) and compatible titles and
    locations. A reliable ID present on only one record cannot degrade to weak company+title
    matching. Weak company+title+location fallback is only used when neither record carries a
    reliable ID and titles/locations are compatible.
    """
    if not isinstance(job_a, dict) or not isinstance(job_b, dict):
        return ""
    company_a = company_key(job_a.get("company"))
    company_b = company_key(job_b.get("company"))
    if company_a and company_b and company_a != company_b:
        return ""
    id_a = normalized_job_id(job_a.get("job_id"))
    id_b = normalized_job_id(job_b.get("job_id"))
    if id_a and id_b:
        return "job_id" if id_a == id_b else ""
    title_a = normalized_title(job_a.get("title"))
    title_b = normalized_title(job_b.get("title"))
    if title_a and title_b and title_a != title_b:
        return ""
    loc_a = normalized_location(job_a.get("location"))
    loc_b = normalized_location(job_b.get("location"))
    if loc_a and loc_b and loc_a != loc_b:
        return ""
    url_a = canonical_url(job_a.get("url"))
    url_b = canonical_url(job_b.get("url"))
    specific_a = is_specific_job_url(job_a.get("url"))
    specific_b = is_specific_job_url(job_b.get("url"))
    if specific_a and specific_b:
        return "url" if url_a and url_a == url_b else ""
    # A reliable source job ID on only one side must not degrade into weak company+title
    # matching; only a matching specific URL (handled above) can confirm identity.
    if id_a or id_b:
        return ""
    if not company_a or not company_b or company_a != company_b:
        return ""
    if not title_a or not title_b or title_a != title_b:
        return ""
    return "company_title"


def jobs_identity_match(job_a: dict, job_b: dict) -> bool:
    return bool(identity_match_kind(job_a, job_b))


def job_identity_keys(job: dict) -> set[str]:
    """Return conservative identity-key hints for one record.

    These keys intentionally prefer the strongest available identity; callers doing duplicate
    matching must use ``jobs_identity_match`` so conflicting IDs/titles and weak generic URLs are
    evaluated contextually rather than merged just because one key overlaps.
    """
    if not isinstance(job, dict):
        return set()
    keys: set[str] = set()
    cleaned_company = company_key(job.get("company"))
    job_id = normalized_job_id(job.get("job_id"))
    if job_id:
        keys.add(f"id:{cleaned_company}:{job_id}" if cleaned_company else f"id:{job_id}")
        return keys
    if is_specific_job_url(job.get("url")):
        canonical = canonical_url(job.get("url"))
        if canonical:
            keys.add(f"url:{canonical}")
            return keys
    title = normalized_title(job.get("title"))
    if cleaned_company and title:
        location = normalized_location(job.get("location"))
        keys.add(f"ct:{cleaned_company}:{title}" + (f":{location}" if location else ""))
    return keys


def freshness(job: dict, *, today: date | None = None, max_days: int = 7) -> dict:
    """Report whether a stored opportunity is fresh, stale, or has an unknown posting date."""
    today = today or date.today()
    posted = normalize_date(job.get("posted"))
    if not posted:
        return {
            "status": "unknown", "posted": "", "age_days": None,
            "max_days": max_days, "message": "posting date unknown",
        }
    try:
        posted_date = date.fromisoformat(posted)
    except ValueError:
        return {
            "status": "unknown", "posted": posted, "age_days": None,
            "max_days": max_days, "message": "posting date unknown",
        }
    age = (today - posted_date).days
    if age < 0:
        return {
            "status": "unknown", "posted": posted, "age_days": age, "max_days": max_days,
            "message": "posting date is in the future",
        }
    if age > max_days:
        return {
            "status": "stale", "posted": posted, "age_days": age, "max_days": max_days,
            "message": f"posted {age} days ago (older than {max_days}-day freshness window)",
        }
    return {
        "status": "fresh", "posted": posted, "age_days": age, "max_days": max_days,
        "message": f"posted {age} day(s) ago" if age > 0 else "posted today",
    }
