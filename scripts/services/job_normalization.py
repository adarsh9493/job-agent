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
    "ref", "refid", "sourceid", "src",
}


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
    """Normalize a URL for equality checks only (original URLs remain unchanged for display)."""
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
    return f"{host}{path}{suffix}"


def normalize_date(value) -> str:
    """Return YYYY-MM-DD for a recognized date, otherwise an empty string (never guessed)."""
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
    for fmt in ("%m/%d/%Y", "%d %b %Y", "%b %d, %Y", "%Y/%m/%d"):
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


def job_identity_keys(job: dict) -> set[str]:
    """Stable identity keys for duplicate checks across repeated scans and sources."""
    keys: set[str] = set()
    cleaned_company = company_key(job.get("company"))
    raw_id = clean_text(job.get("job_id"))
    job_id = re.sub(r"[^a-z0-9]", "", raw_id.lower())
    if job_id:
        keys.add(f"id:{cleaned_company}:{job_id}" if cleaned_company else f"id:{job_id}")
    canonical = canonical_url(job.get("url"))
    if canonical:
        keys.add(f"url:{canonical}")
    if not keys:
        title = clean_text(job.get("title")).lower()
        if cleaned_company and title:
            keys.add(f"ct:{cleaned_company}:{title}")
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
    if age > max_days:
        return {
            "status": "stale", "posted": posted, "age_days": age, "max_days": max_days,
            "message": f"posted {age} days ago (older than {max_days}-day freshness window)",
        }
    if age < -1:
        return {
            "status": "unknown", "posted": posted, "age_days": age, "max_days": max_days,
            "message": "posting date is in the future",
        }
    return {
        "status": "fresh", "posted": posted, "age_days": age, "max_days": max_days,
        "message": f"posted {max(age, 0)} day(s) ago" if age >= 0 else "posted today",
    }
