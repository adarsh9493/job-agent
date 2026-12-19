"""Discover fresh candidate postings on a single company's public career board.

This scanner is not an eligibility or domain gate. The agent must inspect the full
job description and company evidence before a role is queued.

Usage:
    python skills/job-search/scripts/fresh_scan.py --company motional
    python skills/job-search/scripts/fresh_scan.py --company motional --verbose
    python skills/job-search/scripts/fresh_scan.py --probe
"""
from __future__ import annotations

import argparse
from email.utils import parsedate_to_datetime
import http.client
import json
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

_RUNTIME_DIR = Path(__file__).resolve().parents[1] / "runtime"
if str(_RUNTIME_DIR) not in sys.path:
    sys.path.append(str(_RUNTIME_DIR))
import cli_privacy  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
HTTP_TIMEOUT = 15.0
HTTP_RETRIES = 1
HTTP_MAX_RETRIES = 3
HTTP_RETRY_BACKOFF = 0.4
HTTP_REQUEST_BUDGET = 120
HTTP_SCAN_TIME_BUDGET = 120.0
HTTP_MAX_RESPONSE_BYTES = 5_000_000

# company key -> list of board specs. Multiple candidates = probe until one works.
BOARDS: dict[str, list[dict]] = {
    "motional": [{"type": "greenhouse", "token": "motional"}],
    "nuro": [{"type": "greenhouse", "token": "nuro"}],
    # custom site APIs cracked via browser sniff 2026-10-17
    "aurora": [{"type": "aurora_api"}],
    "rivian": [{"type": "rivian_api"}],
    "lucid": [{"type": "greenhouse", "token": "lucid"},
              {"type": "greenhouse", "token": "lucidmotors"}],
    "nvidia": [{"type": "workday", "host": "nvidia.wd5.myworkdayjobs.com",
                "tenant": "nvidia", "site": "NVIDIAExternalCareerSite"}],
    "mobileye": [],
    "applied": [{"type": "ashby", "token": "applied"}],
    "woven": [{"type": "lever", "token": "woven-by-toyota"}],
    "kodiak": [{"type": "greenhouse", "token": "kodiakrobotics"},
               {"type": "greenhouse", "token": "kodiak"}],
    "gatik": [{"type": "greenhouse", "token": "gatikaiinc"}],
    "maymobility": [{"type": "greenhouse", "token": "maymobility"}],
    "torc": [{"type": "greenhouse", "token": "torcrobotics"},
             {"type": "greenhouse", "token": "torc"}],
    # HawkSearch API cracked via browser sniff 2026-10-17 (ClientGuid is public, stable)
    "aptiv": [{"type": "hawksearch", "host": "aptivcareers.searchapi-na.hawksearch.com",
               "guid": "28fad22cfe584b879917858203dd97ce"}],
    # server-rendered Umbraco listing pages (cracked 2026-10-17 via browser sniff;
    # JSON API is cookie-gated, HTML scrape works plain)
    "generalmotors": [{"type": "gm_html", "base": "https://search-careers.gm.com"}],
    # CWS/m-cloud talent-cloud API cracked via browser sniff 2026-10-17
    # (careers.stellantis.com JSONP -> jobsapi-google.m-cloud.io/api/job/search)
    "stellantis": [{"type": "mcloud", "host": "jobsapi-google.m-cloud.io",
                    "org": "companies/16115603-6c1b-4c45-b544-238a4e6c51b3",
                    "base": "https://careers.stellantis.com"}],
    "toyota": [{"type": "greenhouse", "token": "toyotaresearchinstitute"}],
    "honda": [],
    "hyundai": [],
    "kia": [],
    "nissan": [],
    "bmw": [{"type": "successfactors_rss", "base": "https://jobs.bmwgroup.com"}],
    "mercedes": [],
    "vw": [],
    "volvo": [{"type": "greenhouse", "token": "volvocars"}],
    "polestar": [{"type": "greenhouse", "token": "polestar"}],
    "paccar": [{"type": "successfactors_rss", "base": "https://jobs.paccar.com"}],
    "navistar": [],
    "cummins": [{"type": "greenhouse", "token": "cummins"}],
    "bosch": [{"type": "smartrecruiters", "token": "BoschGroup"}],
    "continental": [{"type": "smartrecruiters", "token": "Continental"}],
    "zf": [{"type": "successfactors_rss", "base": "https://jobs.zf.com"}],
    "valeo": [],
    "lear": [{"type": "successfactors_rss", "base": "https://jobs.lear.com"}],
    "visteon": [],
    "harman": [],
    "panasonic": [],
    "denso": [],
    "borgwarner": [{"type": "greenhouse", "token": "borgwarner"}],
    "qualcomm": [],
    "harbinger": [{"type": "greenhouse", "token": "harbingermotors"}],
    "chargepoint": [{"type": "greenhouse", "token": "chargepoint"}],
    "geotab": [{"type": "greenhouse", "token": "geotab"}],
    "scout": [{"type": "greenhouse", "token": "scoutmotors"}],
    "gentex": [{"type": "workday", "host": "gentex.wd5.myworkdayjobs.com",
                "tenant": "gentex", "site": "Gentex"}],
    "adient": [{"type": "workday", "host": "adient.wd3.myworkdayjobs.com",
                "tenant": "adient", "site": "External"}],
    "redwood": [{"type": "greenhouse", "token": "redwoodmaterials"}],
    "waymo": [{"type": "greenhouse", "token": "waymo"}],
    "zoox": [{"type": "lever", "token": "zoox"}],
    "caterpillar": [{"type": "smartrecruiters", "token": "Caterpillar"}],
    "wayve": [{"type": "greenhouse", "token": "wayve"}],
    "stackav": [{"type": "greenhouse", "token": "stackav"}],
    "waabi": [{"type": "greenhouse", "token": "waabi"}],
    "sonatus": [{"type": "greenhouse", "token": "sonatus"}],
    "botauto": [{"type": "greenhouse", "token": "botauto"}],
    "tula": [{"type": "greenhouse", "token": "tulainternational"}],
    "nexteer": [{"type": "successfactors_rss", "base": "https://jobs.nexteer.com"}],
}

# candidates tried in order when the primary token is unreachable (probe order matters)
BOARD_FIXES: dict[str, list[dict]] = {
    "aurora": [{"type": "greenhouse", "token": "aurorainnovation"}],
    "rivian": [{"type": "workday", "host": "rivian.wd1.myworkdayjobs.com",
                "tenant": "rivian", "site": "Rivian"}],
    "nvidia": [{"type": "workday", "host": "nvidia.wd1.myworkdayjobs.com",
                "tenant": "nvidia", "site": "NVIDIA"},
               {"type": "workday", "host": "nvidia.wd5.myworkdayjobs.com",
                "tenant": "nvidia", "site": "NVIDIA"}],
    "applied": [{"type": "ashby", "token": "applied-intuition"}],
    "gatik": [{"type": "greenhouse", "token": "gatikai"}],
    "toyota": [{"type": "greenhouse", "token": "toyotaresearchinstitute"}],
    "volvo": [{"type": "greenhouse", "token": "volvocars"}],
    "polestar": [{"type": "greenhouse", "token": "polestar"}],
    "cummins": [{"type": "workday", "host": "cummins.wd5.myworkdayjobs.com",
                 "tenant": "cummins", "site": "External"}],
    "borgwarner": [{"type": "workday", "host": "borgwarner.wd1.myworkdayjobs.com",
                    "tenant": "borgwarner", "site": "External"}],
    "gentex": [{"type": "workday", "host": "gentex.wd5.myworkdayjobs.com",
                "tenant": "gentex", "site": "Gentex"}],
    "adient": [{"type": "workday", "host": "adient.wd3.myworkdayjobs.com",
                "tenant": "adient", "site": "External"}],
    "caterpillar": [{"type": "workday", "host": "caterpillar.wd5.myworkdayjobs.com",
                     "tenant": "caterpillar", "site": "External"}],
    "wayve": [{"type": "lever", "token": "wayve"}],
    "waabi": [{"type": "lever", "token": "waabi"}],
    "tula": [{"type": "lever", "token": "tula"}],
}

# ---- title filters -------------------------------------------------------
# Candidate-title filter only; the full JD determines ADAS/AD scope.
TESTER = re.compile(
    r"\b(test|testing|validation|verif|integration|hils?|sils?|mils?|"
    r"simulation|sensor validation|test automation|reliability\s+(test|validation))\b", re.I)

# Exclude all development/design/manufacturing/process/quality/supplier/calibration/controls/hardware roles
# Also exclude operator, technician, student, co-op, intern, contract roles
# KEEP: "test engineer", "validation engineer", "verification engineer", "integration test engineer", "integration validation engineer"
DEV_OUT = re.compile(
    r"(software (engineer|developer|intern)|\bswe\b|full.?stack|backend|frontend|"
    r"web ?\d|android|ios\b|machine learning|\bml\b|data (engineer|scientist)|"
    r"research scientist|algorithms?|platform engineer|sre|devops|cloud|"
    r"developer|firmware engineer|application engineer|cloud|"
    r"software engineer|"
    r"hardware engineer|controls engineer|calibration engineer|"
    r"design engineer|development engineer|development.*validation|development.*test|"
    r"project engineer|manufacturing engineer|process engineer|quality engineer|"
    r"hardware reliability|supplier.*engineer|manufacturing.*engineer|"
    r"production engineer|test.*developer|"
    r"embedded.*engineer|ecu.*engineer|diagnostic.*engineer|"
    r"firmware.*engineer|application.*engineer|operator|technician|"
    r"student|co-?op|intern|contract)", re.I)

MGR_OUT = re.compile(r"(\bmanager\b|director|head of|\bvp\b|chief |supervisor)", re.I)
# Related titles that are not primary tester titles but may contain ADAS/AD validation work in the
# full JD. They are only surfaced with --include-adjacent; the full-JD matcher decides relevance.
ADJACENT_TITLE = re.compile(
    r"\b(systems?|integration|automation|hil|sil|mil|simulation|sensor|perception|adas|"
    r"autonomous|autonomy|functional safety|safety|reliability|embedded|software|controls?|"
    r"calibration|diagnostic|platform|quality assurance|qa|verification)\b", re.I)
JUNK_OUT = re.compile(
    r"(intern|co-?op|apprentice|sales|marketing|finance|accounting|\bhr\b|human resources|"
    r"legal|recruiter|talent|procurement|supply chain|buyer|driver|technician|"
    r"product manager|program manager|project manager|customer|field service|"
    r"security engineer|privacy|environmental|health & safety|esg|"
    r"hardware reliability|hw reliability)", re.I)
NON_US = re.compile(
    r"(india|bangalore|bengaluru|pune|hyderabad|chennai|noida|gurgaon|beijing|shanghai|"
    r"germany|munich|berlin|stuttgart|india|japan|tokyo|korea|seoul|china|uk\b|london|"
    r"france|paris|italy|madrid|sweden|gothenburg|netherlands|amsterdam|israel|"
    r"toronto|ontario|quebec|canada|mexico|brazil|poland|czech|romania|hungary|"
    r"austria|spain|portugal|finland|denmark|norway|belgium|taiwan|singapore|"
    r"vietnam|thailand|malaysia|indonesia|australia|korea)", re.I)
US_OK = re.compile(
    r"(united states|\busa?\b|remote|california|texas|michigan|arizona|nevada|georgia|"
    r"illinois|washington|colorado|oregon|massachusetts|pennsylvania|new york|ohio|"
    r"virginia|florida|north carolina|wisconsin|indiana|tenennessee|tennessee|minnesota|"
    r"maryland|missouri|utah|new jersey|connecticut|district of columbia|d\.?c\.?|"
    r"sunnyvale|palo alto|san francisco|los angeles|san diego|irvine|seattle|austin|"
    r"detroit|ann arbor|troy|warren|farmington|plymouth|zeeland|gorham|portland|"
    r"boston|pittsburgh|atlanta|chicago|dallas|houston|denver|phoenix|orlando|"
    r"madison|indianapolis|columbus|nashville|raleigh|charlotte|buffalo|rochester)", re.I)


def _budget_exhausted(diag: dict) -> tuple[bool, str]:
    budget = diag.get("request_budget")
    if budget is not None:
        try:
            if int(diag.get("request_count") or 0) >= int(budget):
                return True, "request budget exceeded for this board"
        except (TypeError, ValueError):
            pass
    deadline = diag.get("deadline")
    if deadline is not None:
        try:
            if time.monotonic() >= float(deadline):
                return True, "time budget exceeded for this board"
        except (TypeError, ValueError):
            pass
    return False, ""


def _record_diag_error(diag: dict, issues: list, error: dict) -> None:
    if len(issues) < 10:
        issues.append(dict(error))
    diag["last_error"] = dict(error)


def _http_request(url: str, *, data=None, headers=None, expect_json=False,
                  diagnostics=None, timeout=None, retries=None):
    """Bounded HTTP fetch with one diagnostic record; returns parsed data/text or None."""
    diag = diagnostics if isinstance(diagnostics, dict) else {}
    timeout_s = HTTP_TIMEOUT if timeout is None else float(timeout)
    retries_left = HTTP_RETRIES if retries is None else max(0, int(retries))
    retries_left = min(retries_left, HTTP_MAX_RETRIES)
    issues = diag.setdefault("issues", [])
    diag.setdefault("last_error", None)
    diag.setdefault("request_count", 0)
    diag.setdefault("retry_count", 0)
    last_error = None
    attempt_index = 0
    for attempt_index in range(retries_left + 1):
        exhausted, reason = _budget_exhausted(diag)
        if exhausted:
            error = {"error_type": "budget_exceeded", "message": reason}
            _record_diag_error(diag, issues, error)
            return None
        diag["request_count"] += 1
        if attempt_index:
            diag["retry_count"] += 1
        try:
            request = urllib.request.Request(url, data=data, headers=headers or {})
            with urllib.request.urlopen(request, timeout=timeout_s) as response:
                try:
                    raw = response.read(HTTP_MAX_RESPONSE_BYTES + 1)
                except TypeError:
                    raw = response.read()
            if isinstance(raw, str):
                raw = raw.encode("utf-8", "replace")
            if len(raw) > HTTP_MAX_RESPONSE_BYTES:
                last_error = {
                    "error_type": "response_too_large",
                    "message": f"response exceeded {HTTP_MAX_RESPONSE_BYTES} bytes",
                }
                break
            if expect_json:
                try:
                    parsed = json.loads(raw.decode("utf-8", "replace"))
                    diag["last_error"] = None
                    return parsed
                except ValueError as error:
                    last_error = {
                        "error_type": "invalid_json",
                        "message": f"invalid JSON response: {error}",
                    }
                    break
            decoded = raw.decode("utf-8", "replace")
            diag["last_error"] = None
            return decoded
        except urllib.error.HTTPError as error:
            code = int(getattr(error, "code", 0) or 0)
            reason = str(getattr(error, "reason", "") or "").strip()
            last_error = {
                "error_type": f"http_{code}" if code else "http_error",
                "message": f"HTTP {code}{' ' + reason if reason else ''}".strip(),
            }
            if 500 <= code < 600 and attempt_index < retries_left:
                if _budget_exhausted(diag)[0]:
                    break
                time.sleep(HTTP_RETRY_BACKOFF)
                continue
            break
        except (TimeoutError, socket.timeout):
            last_error = {"error_type": "timeout",
                          "message": f"request timed out after {timeout_s:g}s"}
            if attempt_index < retries_left:
                if _budget_exhausted(diag)[0]:
                    break
                time.sleep(HTTP_RETRY_BACKOFF)
                continue
            break
        except urllib.error.URLError as error:
            reason = getattr(error, "reason", None)
            if isinstance(reason, (TimeoutError, socket.timeout)) or \
                    "timed out" in str(reason).lower():
                last_error = {"error_type": "timeout",
                              "message": f"request timed out after {timeout_s:g}s"}
            else:
                last_error = {"error_type": "connection_error",
                              "message": f"connection error: {reason or error}"}
            if attempt_index < retries_left:
                if _budget_exhausted(diag)[0]:
                    break
                time.sleep(HTTP_RETRY_BACKOFF)
                continue
            break
        except (OSError, ValueError, http.client.HTTPException) as error:
            last_error = {"error_type": "network_error",
                          "message": str(error) or error.__class__.__name__}
            if attempt_index < retries_left:
                if _budget_exhausted(diag)[0]:
                    break
                time.sleep(HTTP_RETRY_BACKOFF)
                continue
            break
    if last_error is None:
        last_error = {"error_type": "unknown_error", "message": "request failed"}
    last_error["url"] = url
    last_error["attempts"] = attempt_index + 1
    if len(issues) < 10:
        issues.append(dict(last_error))
    diag["last_error"] = dict(last_error)
    return None


def http_json(url: str, payload: dict | None = None, *, diagnostics=None,
              timeout=None, retries=None) -> dict | None:
    data = json.dumps(payload).encode() if payload is not None else None
    return _http_request(
        url, data=data, headers={**UA, "Content-Type": "application/json"},
        expect_json=True, diagnostics=diagnostics, timeout=timeout, retries=retries,
    )


def http_text(url: str, *, diagnostics=None, timeout=None, retries=None) -> str | None:
    return _http_request(
        url, headers=UA, expect_json=False, diagnostics=diagnostics,
        timeout=timeout, retries=retries,
    )


def _board_error(diagnostics: dict, error_type: str, message: str) -> None:
    """Set a board-shape error only when no concrete HTTP/parse error was recorded."""
    if diagnostics.get("last_error") is None:
        diagnostics["last_error"] = {"error_type": error_type, "message": message}


def parse_successfactors_rss(xml_text: str) -> list[dict]:
    """Normalize a SuccessFactors RSS feed into scanner postings."""
    root = ET.fromstring(xml_text)
    jobs = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip().split("?", 1)[0]
        pub_date = (item.findtext("pubDate") or "").strip()
        if not title or not link:
            continue
        location = ""
        match = re.match(r"^(.*?)\s*\(([^()]*)\)\s*$", title)
        if match:
            title, location = match.group(1).strip(), match.group(2).strip()
        posted = ""
        if pub_date:
            try:
                published = parsedate_to_datetime(pub_date)
                if published.tzinfo is None:
                    published = published.replace(tzinfo=timezone.utc)
                posted = published.astimezone(timezone.utc).date().isoformat()
            except (TypeError, ValueError, OverflowError):
                pass
        jobs.append({"title": title, "location": location, "posted": posted, "url": link})
    return jobs


def _workday_posted(text: str) -> str:
    """Normalize Workday 'postedOn' to YYYY-MM-DD. Tenants mix ISO dates with
    relative text ('Posted Today', 'Posted 3 Days Ago', 'Posted 30+ Days Ago')."""
    s = (text or "").strip()
    m = re.match(r"^\d{4}-\d{2}-\d{2}", s)
    if m:
        return m.group(0)
    t = re.sub(r"^posted\s*", "", s, flags=re.I).strip().lower()
    today = date.today()
    if t.startswith("today"):
        return today.isoformat()
    for pat, delta in ((r"^(\d+)\s+day", lambda n: timedelta(days=n)),
                       (r"^(\d+)\s+week", lambda n: timedelta(weeks=n)),
                       (r"^(\d+)\s+month", lambda n: timedelta(days=30 * n))):
        m = re.match(pat, t)
        if m:
            return (today - delta(int(m.group(1)))).isoformat()
    return ""  # '30+ Days Ago' etc. -> unparsable -> skipped by the freshness filter


def fetch_board(spec: dict, *, diagnostics=None, timeout=None,
                retries=None) -> list[dict] | None:
    """Return normalized jobs [{title, location, posted, url, job_id}] or None if unreachable.

    Optional ``diagnostics`` collects per-request issues, retry counts, warnings, and the
    last error so callers can report accurate source failures without changing legacy callers.
    Valid empty board responses return ``[]``; ``None`` means the source was not successfully
    read (unreachable, malformed response, or parse error).
    """
    diag = diagnostics if isinstance(diagnostics, dict) else {}
    diag.setdefault("issues", [])
    diag.setdefault("warnings", [])
    diag.setdefault("request_count", 0)
    diag.setdefault("retry_count", 0)
    diag.setdefault("request_budget", HTTP_REQUEST_BUDGET)
    diag.setdefault("deadline", time.monotonic() + HTTP_SCAN_TIME_BUDGET)
    diag["last_error"] = None
    diag["partial"] = False
    t = spec["type"]
    if t == "greenhouse":
        d = http_json(f"https://boards-api.greenhouse.io/v1/boards/{spec['token']}/jobs?content=false",
                      diagnostics=diag, timeout=timeout, retries=retries)
        if d is None:
            return None
        if not isinstance(d, dict) or not isinstance(d.get("jobs"), list):
            _board_error(diag, "invalid_response",
                         "Greenhouse response did not include a jobs list")
            return None
        out = []
        for j in d["jobs"]:
            if not isinstance(j, dict):
                continue
            location = j.get("location")
            location_name = location.get("name", "") if isinstance(location, dict) \
                else str(location or "")
            out.append({"title": j.get("title", ""), "location": location_name,
                        "posted": str(j.get("first_published") or j.get("updated_at") or "")[:10],
                        "url": j.get("absolute_url", ""),
                        "job_id": str(j.get("id") or "")})
        return out
    if t == "lever":
        d = http_json(f"https://api.lever.co/v0/postings/{spec['token']}?mode=json",
                      diagnostics=diag, timeout=timeout, retries=retries)
        if d is None:
            return None
        if not isinstance(d, list):
            _board_error(diag, "invalid_response", "Lever response was not a list")
            return None
        out = []
        for j in d:
            if not isinstance(j, dict):
                continue
            created = j.get("createdAt")
            posted = ""
            if isinstance(created, (int, float)) and not isinstance(created, bool):
                try:
                    posted = datetime.utcfromtimestamp(created / 1000).strftime("%Y-%m-%d")
                except (ValueError, OSError, OverflowError):
                    posted = ""
            categories = j.get("categories") if isinstance(j.get("categories"), dict) else {}
            out.append({"title": j.get("text", ""),
                        "location": categories.get("location", ""),
                        "posted": posted, "url": j.get("hostedUrl", ""),
                        "job_id": str(j.get("id") or "")})
        return out
    if t == "ashby":
        d = http_json(f"https://api.ashbyhq.com/posting-api/job-board/{spec['token']}",
                      diagnostics=diag, timeout=timeout, retries=retries)
        if d is None:
            return None
        if not isinstance(d, dict) or not isinstance(d.get("jobs"), list):
            _board_error(diag, "invalid_response",
                         "Ashby response did not include a jobs list")
            return None
        return [{"title": j.get("title", ""), "location": j.get("location", ""),
                 "posted": str(j.get("publishedAt") or "")[:10], "url": j.get("jobUrl", ""),
                 "job_id": str(j.get("id") or "")}
                for j in d["jobs"] if isinstance(j, dict)]
    if t == "smartrecruiters":
        d = http_json(f"https://api.smartrecruiters.com/v1/companies/{spec['token']}/postings?limit=250",
                      diagnostics=diag, timeout=timeout, retries=retries)
        if d is None:
            return None
        if not isinstance(d, dict) or not isinstance(d.get("content"), list):
            _board_error(diag, "invalid_response",
                         "SmartRecruiters response did not include a content list")
            return None
        out = []
        for j in d["content"]:
            if not isinstance(j, dict):
                continue
            loc = j.get("location") if isinstance(j.get("location"), dict) else {}
            out.append({"title": j.get("name", ""),
                        "location": f"{loc.get('city','')}, {loc.get('country','')}",
                        "posted": str(j.get("releasedDate") or "")[:10],
                        "url": j.get("jobUrl", ""),
                        "job_id": str(j.get("id") or "")})
        return out
    if t == "workday":
        url = f"https://{spec['host']}/wday/cxs/{spec['tenant']}/{spec['site']}/jobs"
        d = None
        # some tenants reject large pages with HTTP 400 (NVIDIA caps at 20)
        for lim in (40, 20):
            d = http_json(url, {"limit": lim, "offset": 0, "appliedFacets": {},
                                "searchText": ""},
                          diagnostics=diag, timeout=timeout, retries=retries)
            if d is not None:
                break
        if d is None:
            return None
        if not isinstance(d, dict):
            _board_error(diag, "invalid_response", "Workday response was not an object")
            return None
        if "jobsWithPostings" not in d and "jobPostings" not in d:
            _board_error(diag, "invalid_response",
                         "Workday response did not include a postings list")
            return None
        # tenants differ: some return jobsWithPostings, others jobPostings (NVIDIA)
        postings = d.get("jobsWithPostings")
        if not isinstance(postings, list):
            postings = d.get("jobPostings")
        if not isinstance(postings, list):
            _board_error(diag, "invalid_response",
                         "Workday response postings field was not a list")
            return None
        out = []
        for j in postings:
            if not isinstance(j, dict):
                continue
            loc = j.get("locationsText", "")
            # NVIDIA collapses multi-site postings to '5 Locations' — the real
            # location is the first externalPath segment ('/job/US-CA-Remote/…_JR…')
            if not loc or re.fullmatch(r"\d+\s+Locations?", str(loc), re.I):
                seg = str(j.get("externalPath") or "").split("/")
                loc = seg[2].replace("-", " ") if len(seg) > 2 else ""
            ep = str(j.get("externalPath") or "")
            if not ep.startswith("/job/"):
                ep = "/job" + (ep if ep.startswith("/") else "/" + ep) if ep else ""
            tail = str(j.get("id") or "")
            if not tail and "_" in ep:
                tail = ep.rsplit("_", 1)[-1]
            out.append({"title": j.get("title", ""), "location": loc,
                        "posted": _workday_posted(j.get("postedOn", "")),
                        "url": f"https://{spec['host']}{ep}" if ep else "",
                        "job_id": tail})
        return out
    if t == "rivian_api":
        # careers.rivian.com custom API (cracked 2026-10-17); 10 jobs/page, caps at 600
        out = []
        fetched = False
        known_total = None
        capped = True
        for page in range(1, 61):
            d = http_json(f"https://careers.rivian.com/api/jobs?page={page}"
                          "&sortBy=relevance&descending=false&internal=false"
                          "&tags2=Rivian%20Automotive",
                          diagnostics=diag, timeout=timeout, retries=retries)
            if d is None or not isinstance(d, dict) or not isinstance(d.get("jobs"), list):
                if d is not None and (not isinstance(d, dict)
                                      or not isinstance(d.get("jobs"), list)):
                    _board_error(diag, "invalid_response",
                                 "Rivian response did not include a jobs list")
                if not fetched:
                    return None
                diag["partial"] = True
                if len(diag["warnings"]) < 10:
                    diag["warnings"].append(
                        f"page {page} failed; kept {len(out)} posting(s) from earlier pages"
                    )
                break
            fetched = True
            raw_total = d.get("totalCount")
            if raw_total not in (None, ""):
                try:
                    known_total = int(raw_total)
                except (TypeError, ValueError):
                    known_total = known_total
            jobs = d["jobs"]
            if not jobs:
                expected = min(known_total, 600) if known_total is not None else None
                if expected is not None and len(out) < expected:
                    diag["partial"] = True
                    if len(diag["warnings"]) < 10:
                        diag["warnings"].append(
                            f"page {page} returned no jobs before expected total {known_total}; "
                            f"kept {len(out)} posting(s)"
                        )
                capped = False
                break
            for j in jobs:
                if not isinstance(j, dict):
                    continue
                job = j.get("data") if isinstance(j.get("data"), dict) else j
                out.append({"title": job.get("title", ""),
                            "location": job.get("full_location", ""),
                            "posted": str(job.get("posted_date")
                                          or job.get("create_date") or "")[:10],
                            "url": f"https://careers.rivian.com/jobs/{job.get('req_id','')}",
                            "job_id": str(job.get("req_id") or "")})
            expected_total = min(known_total, 600) if known_total is not None else 600
            if len(out) >= expected_total:
                capped = False
                break
        if fetched and known_total is not None and len(out) < known_total \
                and not diag["partial"]:
            diag["partial"] = True
            if len(diag["warnings"]) < 10:
                at_cap = capped or len(out) >= 600
                prefix = "stopped at page cap" if at_cap else "stopped before expected total"
                diag["warnings"].append(
                    f"{prefix} before expected total {known_total}; "
                    f"kept {len(out)} posting(s)"
                )
        return out if fetched else None
    if t == "mcloud":
        # CWS/m-cloud talent-cloud API (Stellantis); GET, plain JSON, US-filtered
        out, off, total = [], 0, 10**9
        fetched = False
        total_known = False
        while off < min(total, 1000):
            q = urllib.parse.urlencode({
                "pageSize": 100, "offset": off, "companyName": spec["org"],
                "customAttributeFilter": 'primary_country="US"',
                "orderBy": "posting_publish_time desc", "queryLanguageCode": "en-US",
                "disableSpellCheck": "true", "enableBroadening": "true"})
            d = http_json(f"https://{spec['host']}/api/job/search?{q}",
                          diagnostics=diag, timeout=timeout, retries=retries)
            if d is None or not isinstance(d, dict) or not isinstance(
                    d.get("searchResults"), list):
                if d is not None and (not isinstance(d, dict)
                                      or not isinstance(d.get("searchResults"), list)):
                    _board_error(diag, "invalid_response",
                                 "m-cloud response did not include a searchResults list")
                if not fetched:
                    return None
                diag["partial"] = True
                if len(diag["warnings"]) < 10:
                    diag["warnings"].append(
                        f"page offset {off} failed; kept {len(out)} posting(s) from earlier pages"
                    )
                break
            fetched = True
            results = d["searchResults"]
            if d.get("totalHits") not in (None, ""):
                try:
                    total = int(d.get("totalHits"))
                    total_known = True
                except (TypeError, ValueError):
                    pass
            if not results:
                if total_known and off < min(total, 1000):
                    diag["partial"] = True
                    if len(diag["warnings"]) < 10:
                        diag["warnings"].append(
                            f"page offset {off} returned no jobs before expected total {total}; "
                            f"kept {len(out)} posting(s)"
                        )
                break
            for r in results:
                if not isinstance(r, dict):
                    continue
                j = r.get("job") if isinstance(r.get("job"), dict) else r
                out.append({"title": j.get("title", ""),
                            "location": (f"{j.get('primary_city','')}, "
                                         f"{j.get('primary_state','')}, United States"),
                            "posted": str(j.get("open_date") or "")[:10],
                            "url": j.get("url") or f"{spec.get('base','')}/job/{j.get('id','')}/",
                            "job_id": str(j.get("id") or "")})
            next_off = off + len(results)
            if next_off <= off:
                break
            off = next_off
        if fetched and total_known and len(out) < total and not diag["partial"]:
            diag["partial"] = True
            if len(diag["warnings"]) < 10:
                at_cap = len(out) >= 1000 or off >= 1000
                prefix = "stopped at page cap" if at_cap else "stopped before expected total"
                diag["warnings"].append(
                    f"{prefix} before expected total {total}; kept {len(out)} posting(s)"
                )
        return out if fetched else None
    if t == "gm_html":
        # search-careers.gm.com (Umbraco, cracked 2026-10-17): server-rendered listing
        # pages (20/page, ?page=N, ?search=<kw> works); the umbraco JSON API is
        # cookie+x-ph gated, so scrape HTML. Posted dates live in each detail
        # page's JSON-LD (datePosted) — fetched only for tester-title matches.
        base = spec["base"]
        out, seen = [], set()
        fetched = False
        for page in range(1, 51):
            h = http_text(f"{base}/en/jobs/" + (f"?page={page}" if page > 1 else ""),
                          diagnostics=diag, timeout=timeout, retries=retries)
            if h is None:
                if page == 1:
                    return None
                diag["partial"] = True
                if len(diag["warnings"]) < 10:
                    diag["warnings"].append(
                        f"page {page} failed; kept {len(out)} posting(s) from earlier pages"
                    )
                break
            fetched = True
            n = 0
            for card in re.split(r'<div class="card card-job', h)[1:]:
                m = re.search(
                    r'<a class="stretched-link" href="(/en/jobs/(jr-[\w-]+)/[^"]+)"[^>]*>([^<]+)</a>',
                    card)
                if not m or m.group(2) in seen:
                    continue
                seen.add(m.group(2))
                loc = re.search(r'sprite\.svg#map-marker"></use></svg>([^<]+)', card)
                out.append({"title": m.group(3).strip(),
                            "location": (loc.group(1).strip() if loc else "") + ", United States",
                            "posted": "", "url": base + m.group(1),
                            "job_id": m.group(2)})
                n += 1
            if n == 0:
                break
        if not fetched:
            return None
        date_failures = 0
        for j in out:
            if TESTER.search(j["title"]):
                detail = http_text(j["url"], diagnostics=diag, timeout=timeout,
                                   retries=retries)
                if detail is None:
                    date_failures += 1
                    continue
                m = re.search(r'"datePosted":\s*"(\d{4}-\d{2}-\d{2})', detail)
                j["posted"] = m.group(1) if m else ""
        if date_failures:
            diag["partial"] = True
            if len(diag["warnings"]) < 10:
                diag["warnings"].append(
                    f"{date_failures} job detail page(s) failed; posting dates unavailable "
                    "for those"
                )
        if not out:
            diag["partial"] = True
            if not diag["issues"] and len(diag["warnings"]) < 10:
                diag["warnings"].append("listing pages contained no job cards")
        return out
    if t == "aurora_api":
        # aurora.tech /api/jobs-index (Ashby-backed, cracked 2026-10-17); board caps at 100
        d = http_json("https://aurora.tech/api/jobs-index", diagnostics=diag,
                      timeout=timeout, retries=retries)
        if d is None:
            return None
        if not isinstance(d, dict) or not isinstance(d.get("jobs"), list):
            _board_error(diag, "invalid_response",
                         "Aurora response did not include a jobs list")
            return None
        return [{"title": j.get("title", ""),
                 "location": "; ".join(j.get("locations") or [])
                 if isinstance(j.get("locations"), list) else str(j.get("locations") or ""),
                 "posted": str(j.get("publishedDate") or "")[:10],
                 "url": j.get("applyLink", ""),
                 "job_id": str(j.get("id") or "")}
                for j in d["jobs"] if isinstance(j, dict)]
    if t == "hawksearch":
        # HawkSearch v2 POST API (Aptiv careers, cracked 2026-10-17); 16/page, ~40 pages
        out = []
        fetched = False
        expected_pages = None
        for page in range(1, 41):
            payload = {"ClientData": {"UserAgent": UA["User-Agent"], "VisitId": "0",
                                      "VisitorId": "0", "Custom": {"custom": None}},
                       "Keyword": "", "FacetSelections": {}, "PageNo": page,
                       "IndexName": "", "IgnoreSpellcheck": False,
                       "ClientGuid": spec["guid"], "Is100CoverageTurnedOn": False}
            d = http_json(f"https://{spec['host']}/api/v2/search/", payload,
                          diagnostics=diag, timeout=timeout, retries=retries)
            if d is None or not isinstance(d, dict) or not isinstance(d.get("Results"), list):
                if d is not None and (not isinstance(d, dict)
                                      or not isinstance(d.get("Results"), list)):
                    _board_error(diag, "invalid_response",
                                 "HawkSearch response did not include a Results list")
                if not fetched:
                    return None
                diag["partial"] = True
                if len(diag["warnings"]) < 10:
                    diag["warnings"].append(
                        f"page {page} failed; kept {len(out)} posting(s) from earlier pages"
                    )
                break
            fetched = True
            pag = d.get("Pagination") if isinstance(d.get("Pagination"), dict) else {}
            try:
                nof_pages = int(pag.get("NofPages") or 0) or None
            except (TypeError, ValueError):
                nof_pages = None
            reduced_from = None
            if nof_pages is not None:
                if expected_pages is not None and nof_pages < expected_pages:
                    diag["partial"] = True
                    reduced_from = expected_pages
                    expected_pages = nof_pages
                else:
                    expected_pages = nof_pages if expected_pages is None \
                        else max(expected_pages, nof_pages)
            results = d["Results"]
            if not results:
                if reduced_from is not None:
                    diag["partial"] = True
                    if len(diag["warnings"]) < 10:
                        diag["warnings"].append(
                            f"page {page} reduced expected page count (expected "
                            f"{reduced_from} page(s), got {expected_pages}); "
                            f"kept {len(out)} posting(s)"
                        )
                elif expected_pages is not None and expected_pages > 1 \
                        and page <= expected_pages:
                    diag["partial"] = True
                    if len(diag["warnings"]) < 10:
                        diag["warnings"].append(
                            f"page {page} returned no jobs before expected {expected_pages} "
                            f"page(s); kept {len(out)} posting(s)"
                        )
                break
            for j in results:
                if not isinstance(j, dict):
                    continue
                doc = j.get("Document") if isinstance(j.get("Document"), dict) else {}
                def _first(value):
                    if isinstance(value, list):
                        return value[0] if value else ""
                    return value or ""
                out.append({"title": _first(doc.get("title")),
                            "location": _first(doc.get("primarylocation")),
                            "posted": str(_first(doc.get("created_moment")) or "")[:10],
                            "url": _first(doc.get("link")),
                            "job_id": str(_first(doc.get("id")) or "")})
            if reduced_from is not None:
                if len(diag["warnings"]) < 10:
                    diag["warnings"].append(
                        f"page {page} reduced expected page count (expected "
                        f"{reduced_from} page(s), got {expected_pages}); "
                        f"kept {len(out)} posting(s)"
                    )
                break
            if expected_pages is not None and page >= expected_pages:
                break
        if fetched and expected_pages is not None and not diag["partial"]:
            if expected_pages > 40:
                diag["partial"] = True
                if len(diag["warnings"]) < 10:
                    diag["warnings"].append(
                        f"stopped at page cap before expected {expected_pages} page(s); "
                        f"kept {len(out)} posting(s)"
                    )
        return out if fetched else None
    if t == "successfactors_rss":
        url = (f"{spec['base']}/services/rss/job/?locale=en_US"
               f"&keywords={urllib.parse.quote('')}")
        xml_text = http_text(url, diagnostics=diag, timeout=timeout, retries=retries)
        if xml_text is None:
            return None
        try:
            return parse_successfactors_rss(xml_text)
        except ET.ParseError as error:
            _board_error(diag, "parse_error", f"invalid RSS/XML response: {error}")
            return None
    return None


def in_scope(title: str) -> str | None:
    if not TESTER.search(title):
        return "no-tester-keyword"
    if MGR_OUT.search(title):
        return "manager"
    if JUNK_OUT.search(title):
        return "junk"
    # Exclude all development/design/hardware/manufacturing/process/quality/supplier/calibration/controls roles
    # even if they have "validation" or "test" in the title (e.g., "Hardware Development and Validation Engineer")
    # Only allow titles where PRIMARY role is explicitly test/validation/verification/HIL/SIL/MIL
    if DEV_OUT.search(title):
        return "dev"
    return None


def classify_title(title: str) -> dict:
    """Policy prefilter plus an adjacent-title hint for full-JD review.

    ``primary`` preserves the existing strict tester-title policy. ``adjacent`` is not an
    eligibility decision; it only says the full JD deserves matching when --include-adjacent is
    used. Manager/junk/non-related titles remain excluded.
    """
    reason = in_scope(title)
    if reason is None:
        return {"scope": "primary", "reason": None}
    if reason in ("manager", "junk"):
        return {"scope": "excluded", "reason": reason}
    if ADJACENT_TITLE.search(title):
        return {"scope": "adjacent", "reason": reason}
    return {"scope": "excluded", "reason": reason}


@cli_privacy.redact_io
def main() -> int:
    ap = cli_privacy.RedactingArgumentParser()
    ap.add_argument("--max-days", type=int, default=7)
    ap.add_argument("--company", choices=sorted(BOARDS), help="scan one approved company board")
    ap.add_argument("--probe", action="store_true", help="only report reachable boards")
    ap.add_argument("--verbose", action="store_true", help="show filtered-out fresh roles too")
    ap.add_argument("--include-adjacent", action="store_true",
                    help="surface related titles for full-JD matching; primary policy still applies")
    args = ap.parse_args()

    if not args.company and not args.probe:
        ap.error("--company is required for a job scan; use --probe only to check board availability")

    today = date.today()
    cutoff = today - timedelta(days=args.max_days)
    keys = [args.company] if args.company else list(BOARDS)
    print(f"fresh_scan — {today} (<= {args.max_days}d, US, tester-only)\n")
    for k in keys:
        specs = BOARDS.get(k, []) + BOARD_FIXES.get(k, [])
        if not specs:
            print(f"  {k:<14} NO AUTOMATED SCAN ADAPTER — search official career portal directly")
            continue
        jobs = None
        for spec in specs:
            jobs = fetch_board(spec)
            if jobs is not None:
                if args.probe:
                    print(f"  {k:<14} OK via {spec['type']}:{spec.get('token', spec.get('host'))} ({len(jobs)} jobs)")
                break
        if jobs is None:
            print(f"  {k:<14} UNREACHABLE ({', '.join(s['type'] for s in specs)})")
            continue
        if args.probe:
            continue
        hits, shown = [], 0
        for j in jobs:
            try:
                posted = date.fromisoformat(str(j["posted"])[:10])
            except ValueError:
                continue
            if posted < cutoff:
                continue
            age = (today - posted).days
            loc = j["location"] or ""
            if NON_US.search(loc):
                reason = "non-US"
                scope = "excluded"
            else:
                scope_info = classify_title(j["title"])
                scope = scope_info["scope"]
                reason = scope_info["reason"]
                if scope == "adjacent" and not args.include_adjacent:
                    reason = reason or "adjacent"
            if scope == "excluded" and not args.verbose:
                continue
            if scope == "adjacent" and not args.include_adjacent and not args.verbose:
                continue
            if scope == "primary":
                flag = "CANDIDATE"
            elif scope == "adjacent":
                flag = "ADJACENT"
            else:
                flag = f"out({reason})"
            hits.append((age, f"    {flag} [{age:>2}d] {j['title'][:78]} | {loc[:40]} | {j['url']}"))
        hits.sort()
        if not hits:
            if args.verbose:
                print(f"  --- {k} --- 0 fresh in-scope US jobs")
            continue
        printed = False
        for age, line in hits:
            if not args.verbose and age > args.max_days:
                continue
            if not printed:
                print(f"  --- {k} ---")
                printed = True
            print(line)
    return 0


if __name__ == "__main__":
    sys.exit(cli_privacy.run_safely(main))
