"""Discover fresh candidate postings on a single company's public career board.

This scanner is not an eligibility or domain gate. The agent must inspect the full
job description and company evidence before a role is queued.

Usage:
    python skills/job-search/scripts/fresh_scan.py --company motional
    python skills/job-search/scripts/fresh_scan.py --company motional --verbose
    python skills/job-search/scripts/fresh_scan.py --company motional --focus ivi
    python skills/job-search/scripts/fresh_scan.py --probe
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from email.utils import parsedate_to_datetime
import html
import json
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "scripts" / "runtime"
if str(RUNTIME) not in sys.path:
    sys.path.append(str(RUNTIME))
import company_policy  # noqa: E402
import jd_gates  # noqa: E402
import search_profile  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
REQUEST_TIMEOUT = 20
RETRY_ATTEMPTS = 2
RETRY_DELAY = 0.4
MAX_WORKERS = 4
HOST_MIN_INTERVAL = 0.20
_HOST_LOCK = threading.Lock()
_HOST_LAST: dict[str, float] = {}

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
    r"\b(test|testing|validation|verif\w*|integration|hils?|sils?|mils?|"
    r"simulation|sensor validation|test automation|reliability\s+(test|validation))\b", re.I)

REJECT_SAMPLE_LIMIT = 40


def _reject(entry: dict, reason: str, title: str = "", url: str = "") -> None:
    """Count every rejection by gate; keep only the first 40 for display."""
    counts = entry.setdefault("rejection_counts", {})
    counts[reason] = int(counts.get(reason) or 0) + 1
    sample = entry.setdefault("rejected", [])
    if len(sample) < REJECT_SAMPLE_LIMIT:
        sample.append({"reason": reason, "title": title, "url": url})

# Session-selected keyword focus. Config is the single source of truth; legacy
# keys remain accepted for existing checkpoints but are not shown in the UI.
ROLE_FOCI = search_profile.allowed(include_aliases=True)
DEFAULT_FOCUS = search_profile.DEFAULT
FOCUS_PATTERNS = {key: search_profile.pattern(key) for key in search_profile.KEYS}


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


def _polite_wait(url: str) -> None:
    """Keep a small gap between calls to the same host; scan workers stay bounded."""
    host = urllib.parse.urlparse(url).netloc.lower()
    with _HOST_LOCK:
        last = _HOST_LAST.get(host, 0.0)
        wait = max(0.0, HOST_MIN_INTERVAL - (time.monotonic() - last))
        _HOST_LAST[host] = time.monotonic() + wait
    if wait:
        time.sleep(wait)


def _request(url: str, payload: dict | None = None) -> bytes | None:
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {**UA, "Content-Type": "application/json"} if data else dict(UA)
    request = urllib.request.Request(url, data=data, headers=headers)
    for attempt in range(RETRY_ATTEMPTS):
        _polite_wait(url)
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if 400 <= error.code < 500:
                return None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            pass
        if attempt + 1 < RETRY_ATTEMPTS:
            time.sleep(RETRY_DELAY * (attempt + 1))
    return None


def http_json(url: str, payload: dict | None = None) -> dict | None:
    body = _request(url, payload)
    if body is None:
        return None
    try:
        return json.loads(body.decode("utf-8", "replace"))
    except (ValueError, UnicodeError):
        return None


def http_text(url: str) -> str | None:
    body = _request(url)
    if body is None:
        return None
    return body.decode("utf-8", "replace")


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


def job_id_from(url: str, raw: dict | None = None) -> str:
    """Best-effort ATS job ID; the URL is still kept as the secondary dedupe key."""
    raw = raw or {}
    for key in ("id", "job_id", "jobId", "requisitionId", "req_id", "externalId"):
        value = raw.get(key)
        if value:
            return str(value).strip()
    link = str(url or "").split("?", 1)[0].rstrip("/")
    for pattern in (
        r"/jobs?/([^/]+)", r"/postings?/[^/]+/([^/]+)", r"/job/[^/]+/([^/]+)",
        r"(_JR\d+)", r"/([A-Za-z0-9_-]{6,})$",
    ):
        match = re.search(pattern, link, re.I)
        if match:
            return match.group(1).strip()
    return ""


ENTITY = re.compile(r"&(?:[a-zA-Z][a-zA-Z0-9]{1,31}|#\d{1,7}|#x[0-9a-fA-F]{1,6});")


def unescape_title(title: str) -> str:
    """Decode HTML entities in an ATS title; a second pass catches double encoding."""
    text = html.unescape(str(title or ""))
    if ENTITY.search(text):
        text = html.unescape(text)
    return text.strip()


def _strip_tags(markup: str) -> str:
    """Crude tag stripper for ATS descriptions that only ship HTML."""
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", str(markup or ""), flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", "\n", text)
    text = html.unescape(text).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def normalize_posting(raw: dict, company: str, key: str, adapter: str) -> dict:
    """One stable posting shape for funnel counting, snapshots, and JD fetch."""
    title = unescape_title(str(raw.get("title") or ""))
    url = str(raw.get("url") or "").strip()
    posted = str(raw.get("posted") or "")[:10]
    try:
        age = (date.today() - date.fromisoformat(posted)).days if posted else None
    except ValueError:
        posted, age = "", None
    return {
        "company": company,
        "company_key": key,
        "adapter": adapter,
        "job_id": job_id_from(url, raw),
        "title": title,
        "location": str(raw.get("location") or "").strip(),
        "posted": posted,
        "age": age,
        "url": url,
        "description": str(raw.get("description") or "").strip(),
    }


def fetch_board(spec: dict) -> list[dict] | None:
    """Return normalized jobs [{title, location, posted: date, url}] or None if board unreachable."""
    t = spec["type"]
    if t == "greenhouse":
        d = http_json(f"https://boards-api.greenhouse.io/v1/boards/{spec['token']}/jobs?content=false")
        if d is None or "jobs" not in d:
            return None
        out = []
        for j in d["jobs"]:
            posted = (j.get("first_published") or j.get("updated_at") or "")[:10]
            out.append({"title": j.get("title", ""), "location": (j.get("location") or {}).get("name", ""),
                        "posted": posted, "url": j.get("absolute_url", "")})
        return out
    if t == "lever":
        d = http_json(f"https://api.lever.co/v0/postings/{spec['token']}?mode=json")
        if not isinstance(d, list):
            return None
        return [{"title": j.get("text", ""), "location": (j.get("categories") or {}).get("location", ""),
                 "posted": datetime.utcfromtimestamp(j["createdAt"] / 1000).strftime("%Y-%m-%d"),
                 "url": j.get("hostedUrl", ""),
                 "description": j.get("descriptionPlain") or j.get("description") or ""}
                for j in d]
    if t == "ashby":
        d = http_json(f"https://api.ashbyhq.com/posting-api/job-board/{spec['token']}")
        if not d or not d.get("jobs"):
            return None
        return [{"title": j.get("title", ""), "location": j.get("location", ""),
                 "posted": (j.get("publishedAt") or "")[:10], "url": j.get("jobUrl", ""),
                 "description": j.get("descriptionPlain")
                 or _strip_tags(j.get("descriptionHtml") or "")}
                for j in d["jobs"]]
    if t == "smartrecruiters":
        d = http_json(f"https://api.smartrecruiters.com/v1/companies/{spec['token']}/postings?limit=250")
        if not d or not d.get("content"):
            return None
        out = []
        for j in d["content"]:
            loc = j.get("location") or {}
            # Bosch (and some other tenants) omit jobUrl on the list; the public
            # posting URL is always /{token}/{postingId}.
            url = j.get("jobUrl") or (f"https://jobs.smartrecruiters.com/"
                                      f"{spec['token']}/{j.get('id', '')}"
                                      if j.get("id") else "")
            out.append({"title": j.get("name", ""),
                        "location": f"{loc.get('city','')}, {loc.get('country','')}",
                        "posted": (j.get("releasedDate") or "")[:10], "url": url})
        return out
    if t == "workday":
        url = f"https://{spec['host']}/wday/cxs/{spec['tenant']}/{spec['site']}/jobs"
        d = None
        # some tenants reject large pages with HTTP 400 (NVIDIA caps at 20)
        for lim in (40, 20):
            d = http_json(url, {"limit": lim, "offset": 0, "appliedFacets": {}, "searchText": ""})
            if d is not None:
                break
        # tenants differ: some return jobsWithPostings, others jobPostings (NVIDIA)
        postings = (d or {}).get("jobsWithPostings") or (d or {}).get("jobPostings")
        if not postings:
            return None
        out = []
        for j in postings:
            loc = j.get("locationsText", "")
            # NVIDIA collapses multi-site postings to '5 Locations' — the real
            # location is the first externalPath segment ('/job/US-CA-Remote/…_JR…')
            if not loc or re.fullmatch(r"\d+\s+Locations?", loc, re.I):
                seg = (j.get("externalPath") or "").split("/")
                loc = seg[2].replace("-", " ") if len(seg) > 2 else ""
            ep = j.get("externalPath", "")
            out.append({"title": j.get("title", ""), "location": loc,
                        "posted": _workday_posted(j.get("postedOn", "")),
                        # externalPath already starts with '/job/' on most tenants
                        "url": f"https://{spec['host']}{ep if ep.startswith('/job/') else '/job' + ep}"})
        return out
    if t == "rivian_api":
        # careers.rivian.com custom API (cracked 2026-10-17); 10 jobs/page, caps at 600
        out = []
        for page in range(1, 61):
            d = http_json(f"https://careers.rivian.com/api/jobs?page={page}"
                          "&sortBy=relevance&descending=false&internal=false&tags2=Rivian%20Automotive")
            if not d or not d.get("jobs"):
                break
            for j in d["jobs"]:
                j = j.get("data") or j
                out.append({"title": j.get("title", ""), "location": j.get("full_location", ""),
                            "posted": (j.get("posted_date") or j.get("create_date") or "")[:10],
                            "url": f"https://careers.rivian.com/jobs/{j.get('req_id','')}"})
            if len(out) >= min(d.get("totalCount") or 10**9, 600):
                break
        return out or None
    if t == "mcloud":
        # CWS/m-cloud talent-cloud API (Stellantis); GET, plain JSON, US-filtered
        out, off, total = [], 0, 10**9
        while off < min(total, 1000):
            q = urllib.parse.urlencode({
                "pageSize": 100, "offset": off, "companyName": spec["org"],
                "customAttributeFilter": 'primary_country="US"',
                "orderBy": "posting_publish_time desc", "queryLanguageCode": "en-US",
                "disableSpellCheck": "true", "enableBroadening": "true"})
            d = http_json(f"https://{spec['host']}/api/job/search?{q}")
            if not d or not d.get("searchResults"):
                break
            total = d.get("totalHits") or total
            for r in d["searchResults"]:
                j = r.get("job") or r
                out.append({"title": j.get("title", ""),
                            "location": (f"{j.get('primary_city','')}, {j.get('primary_state','')}, "
                                         "United States"),
                            "posted": (j.get("open_date") or "")[:10],
                            "url": j.get("url") or f"{spec.get('base','')}/job/{j.get('id','')}/"})
            off += len(d["searchResults"])
        return out or None
    if t == "gm_html":
        # search-careers.gm.com (Umbraco, cracked 2026-10-17): server-rendered listing
        # pages (20/page, ?page=N, ?search=<kw> works); the umbraco JSON API is
        # cookie+x-ph gated, so scrape HTML. Posted dates live in each detail
        # page's JSON-LD (datePosted) — fetched only for tester-title matches.
        base = spec["base"]
        out, seen = [], set()
        for page in range(1, 51):
            h = http_text(f"{base}/en/jobs/" + (f"?page={page}" if page > 1 else ""))
            if not h:
                break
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
                            "posted": "", "url": base + m.group(1)})
                n += 1
            if n == 0:
                break
        for j in out:
            if TESTER.search(j["title"]):
                d = http_text(j["url"]) or ""
                m = re.search(r'"datePosted":\s*"(\d{4}-\d{2}-\d{2})', d)
                j["posted"] = m.group(1) if m else ""
        return out or None
    if t == "aurora_api":
        # aurora.tech /api/jobs-index (Ashby-backed, cracked 2026-10-17); board caps at 100
        d = http_json("https://aurora.tech/api/jobs-index")
        if not d or not d.get("jobs"):
            return None
        return [{"title": j.get("title", ""), "location": "; ".join(j.get("locations") or []),
                 "posted": j.get("publishedDate", ""), "url": j.get("applyLink", "")}
                for j in d["jobs"]]
    if t == "hawksearch":
        # HawkSearch v2 POST API (Aptiv careers, cracked 2026-10-17); 16/page, ~40 pages
        out = []
        for page in range(1, 41):
            payload = {"ClientData": {"UserAgent": UA["User-Agent"], "VisitId": "0", "VisitorId": "0",
                                      "Custom": {"custom": None}},
                       "Keyword": "", "FacetSelections": {}, "PageNo": page, "IndexName": "",
                       "IgnoreSpellcheck": False, "ClientGuid": spec["guid"],
                       "Is100CoverageTurnedOn": False}
            d = http_json(f"https://{spec['host']}/api/v2/search/", payload)
            if not d or not d.get("Results"):
                break
            for j in d["Results"]:
                doc = j.get("Document") or {}
                out.append({"title": (doc.get("title") or [""])[0],
                            "location": (doc.get("primarylocation") or [""])[0],
                            "posted": ((doc.get("created_moment") or [""])[0])[:10],
                            "url": (doc.get("link") or [""])[0]})
            pag = d.get("Pagination") or {}
            if page >= (pag.get("NofPages") or 1):
                break
        return out or None
    if t == "successfactors_rss":
        url = (f"{spec['base']}/services/rss/job/?locale=en_US"
               f"&keywords={urllib.parse.quote('')}")
        xml_text = http_text(url)
        if xml_text is None:
            return None
        try:
            return parse_successfactors_rss(xml_text)
        except ET.ParseError:
            return None
    return None


def title_bucket(title: str, focus: str = DEFAULT_FOCUS) -> tuple[str, str]:
    """Classify a title as in / ambiguous / out without reading the full JD.

    A title with a tester keyword plus a conflicting development/hardware word is
    ambiguous, not automatically out. At on-road AV and OEM/Tier-1 companies the
    full JD decides scope; elsewhere it stays parked for review.
    """
    if focus not in FOCUS_PATTERNS:
        if search_profile.focus(focus) is None:
            return "out", "invalid-focus"
    excluded = search_profile.excluded(title)
    if excluded:
        return "out", f"exclude:{excluded}"
    if not TESTER.search(title):
        return "out", "no-tester-keyword"
    if MGR_OUT.search(title):
        return "out", "manager"
    if JUNK_OUT.search(title):
        return "out", "junk"
    pattern = FOCUS_PATTERNS.get(focus) or search_profile.pattern(focus)
    if pattern is not None and not pattern.search(title):
        return "out", f"focus:{focus}"
    if DEV_OUT.search(title):
        return "ambiguous", "ambiguous-title"
    return "in", "title-pass"


def in_scope(title: str, focus: str = DEFAULT_FOCUS) -> str | None:
    """Backward-compatible wrapper: None = in, any string = out or ambiguous."""
    bucket, reason = title_bucket(title, focus)
    if bucket == "in":
        return None
    return reason


def spec_from_ats(ats) -> dict | None:
    """Build the scanner spec from the company entry; no company-specific code."""
    if not isinstance(ats, dict):
        return None
    kind = str(ats.get("type") or "")
    if kind in {"greenhouse", "lever", "ashby", "smartrecruiters"}:
        slug = str(ats.get("slug") or ats.get("tenant") or "")
        return {"type": kind, "token": slug} if slug else None
    if kind == "workday":
        tenant = str(ats.get("tenant") or "")
        host = str(ats.get("host") or (f"{tenant}.wd1.myworkdayjobs.com" if tenant else ""))
        if not host:
            return None
        return {"type": "workday", "host": host, "tenant": tenant,
                "site": str(ats.get("site") or "External")}
    return None


def company_specs(company: dict) -> list[dict]:
    """Entry ats wins; the legacy board tables remain the fallback."""
    key = str(company.get("key") or "")
    ats = company.get("ats")
    if isinstance(ats, dict) and ats.get("type"):
        spec = spec_from_ats(ats)
        if spec:
            return [spec]
    return BOARDS.get(key, []) + BOARD_FIXES.get(key, [])


def approved_companies() -> list[dict]:
    """Approved companies through the data-owned slice helper, minus config exclusions."""
    helper = ROOT / "scripts" / "runtime" / "companies.py"
    result = subprocess.run([sys.executable, str(helper), "list"], cwd=ROOT,
                            capture_output=True, text=True, check=False)
    if result.returncode != 0:
        return []
    try:
        rows = json.loads(result.stdout.strip() or "[]")
    except ValueError:
        return []
    excluded = company_policy.excluded_names()
    return [row for row in rows
            if isinstance(row, dict) and str(row.get("name") or "").strip() not in excluded]


def freshness_label(posted: str, max_days: int, baseline: bool) -> tuple[str, int]:
    """24h first, then 7d/30d baseline; unknown dates are first-seen candidates."""
    if not posted:
        return "first-seen", 2
    try:
        age = (date.today() - date.fromisoformat(posted[:10])).days
    except ValueError:
        return "first-seen", 2
    if age < 0:
        age = 0
    if age <= 1:
        return "24h", 0
    if age <= max_days:
        return "baseline" if baseline else "7d", 1 if not baseline else 3
    return "stale", 9


def scan_company(key: str, company: str, focus: str = DEFAULT_FOCUS, max_days: int = 7,
                 baseline: bool = False, blocked: bool = False) -> dict:
    """Scan one approved board. No JD fetch, application, or direct data write."""
    entry = {
        "key": key, "company": company, "status": "no_adapter", "adapter": None,
        "posted_total": 0, "fresh_total": 0, "filtered": 0,
        "candidates": [], "ambiguous": [], "postings": [], "rejected": [],
        "rejection_counts": {}, "blocked": blocked,
        "counts": {"found": 0, "title": 0, "fresh": 0, "eligible": 0,
                   "not_duplicate": 0, "jd_pass": 0},
    }
    specs = BOARDS.get(key, []) + BOARD_FIXES.get(key, [])
    if not specs:
        _reject(entry, "no-adapter")
        return entry

    jobs = None
    used = None
    for spec in specs:
        jobs = fetch_board(spec)
        if jobs is not None:
            used = spec
            break
    if jobs is None:
        entry["status"] = "unreachable"
        _reject(entry, "board-unreachable")
        return entry

    entry["status"] = "ok"
    entry["posted_total"] = len(jobs)
    entry["adapter"] = {"type": used["type"], "token": used.get("token"),
                        "host": used.get("host"), "base": used.get("base")}
    entry["counts"]["found"] = len(jobs)
    line = company_policy.business_line(company)
    jd_business = line in {"on-road-av", "oem", "tier1"} or company_policy.requires_role_check(company)

    for raw in jobs:
        posting = normalize_posting(raw, company, key, str(used["type"]))
        title = posting["title"]
        loc = posting["location"]
        screen = jd_gates.posting_screen(f"{title}\n{loc}")
        posting["visa_sponsorship"] = screen["visa_sponsorship"]
        if NON_US.search(loc) and not US_OK.search(loc):
            reason = "non-US"
        elif not screen["pass"]:
            reason = "visa-ineligible"
        else:
            bucket, title_reason = title_bucket(title, focus)
            reason = "" if bucket != "out" else title_reason
            posting["title_bucket"] = bucket
            posting["title_reason"] = title_reason
        if reason:
            _reject(entry, reason, title, posting["url"])
            continue
        entry["counts"]["title"] += 1

        label, rank = freshness_label(posting["posted"], max_days, baseline)
        posting["freshness"] = label
        posting["freshness_rank"] = rank
        if rank == 9:
            _reject(entry, "stale", title, posting["url"])
            continue
        entry["counts"]["fresh"] += 1
        entry["counts"]["eligible"] += 1
        entry["postings"].append(posting)

        score, match_reason = search_profile.match_reason(title, focus)
        row = {**posting, "freshness": label, "freshness_rank": rank,
               "match_score": score, "match_reason": match_reason}
        if posting["title_bucket"] == "ambiguous":
            row["jd_required"] = jd_business
            row["jd_reason"] = "ambiguous-title" if jd_business else "ambiguous-title-review"
            entry["ambiguous"].append(row)
        else:
            entry["candidates"].append(row)
    entry["fresh_total"] = len(entry["candidates"]) + len(entry["ambiguous"])
    return entry


def coverage_report(companies: list[dict], entries: list[dict]) -> dict:
    """Coverage is honest: no adapter or unreachable means genuinely unscanned."""
    by_key = {row["key"]: row for row in companies}
    by_adapter: dict[str, int] = {}
    unscanned = []
    for entry in entries:
        adapter = (entry.get("adapter") or {}).get("type")
        if adapter:
            by_adapter[str(adapter)] = by_adapter.get(str(adapter), 0) + 1
        if entry.get("status") in {"no_adapter", "unreachable"}:
            row = by_key.get(entry["key"], {})
            unscanned.append({
                "company": entry.get("company") or row.get("name") or entry["key"],
                "key": entry["key"], "status": entry["status"],
                "importance": company_policy.importance(row.get("name") or entry.get("company", "")),
                "index": row.get("index", 999),
            })
    unscanned.sort(key=lambda row: (-row["importance"], row["index"]))
    return {
        "approved": len(companies),
        "scanned": sum(1 for row in entries if row.get("status") == "ok"),
        "no_adapter": sum(1 for row in entries if row.get("status") == "no_adapter"),
        "unreachable": sum(1 for row in entries if row.get("status") == "unreachable"),
        "by_adapter": by_adapter,
        "unscanned_ranked": unscanned,
        "proposed_companies": company_policy.proposals(),
    }


def scan_all(focus: str = DEFAULT_FOCUS, max_days: int = 7, baseline: bool = False,
             resume_from: list[str] | None = None, progress=None) -> dict:
    """Full approved-board scan with bounded concurrency and per-host politeness."""
    companies = approved_companies()
    entries_by_key: dict[str, dict] = {}
    resume = set(resume_from or [])
    selected = [row for row in companies if not resume or row["key"] in resume] if resume else companies
    pending = {row["key"] for row in selected}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {
            pool.submit(scan_company, str(row["key"]), str(row["name"]), focus, max_days,
                        baseline, bool(row.get("blocked"))): row
            for row in selected
        }
        for future in as_completed(futures):
            row = futures[future]
            try:
                entry = future.result()
            except Exception as error:  # a failed company must not abort the full scan
                entry = {"key": row["key"], "company": row["name"], "status": "unreachable",
                         "adapter": None, "posted_total": 0, "fresh_total": 0, "filtered": 0,
                         "candidates": [], "ambiguous": [], "postings": [],
                         "rejected": [{"reason": f"scan-error: {error}", "title": "", "url": ""}],
                         "counts": {"found": 0, "title": 0, "fresh": 0, "eligible": 0,
                                    "not_duplicate": 0, "jd_pass": 0}, "blocked": False}
            entry["index"] = row.get("index", 999)
            entries_by_key[entry["key"]] = entry
            pending.discard(entry["key"])
            if progress is not None:
                progress(len(entries_by_key), len(selected), sorted(pending), entry)
    ordered = [entries_by_key[row["key"]] for row in companies if row["key"] in entries_by_key]
    return {
        "date": date.today().isoformat(), "focus": focus, "max_days": max_days,
        "baseline": baseline, "mode": "all", "concurrency": MAX_WORKERS,
        "companies": ordered, "coverage": coverage_report(companies, ordered),
    }


def _print_report(report: dict, verbose: bool) -> None:
    for entry in report["companies"]:
        name = entry.get("company") or entry["key"]
        status = entry["status"]
        if status == "no_adapter":
            print(f"  {name:<28} NO AUTOMATED SCAN ADAPTER")
        elif status == "unreachable":
            print(f"  {name:<28} UNREACHABLE")
        else:
            adapter = (entry.get("adapter") or {}).get("type", "?")
            print(f"  {name:<28} {adapter:<18} found={entry['counts']['found']} "
                  f"title={entry['counts']['title']} fresh={entry['counts']['fresh']}")
        if verbose:
            for row in entry.get("rejected", []):
                print(f"    out({row['reason']}): {row['title'][:70]} {row['url']}")
    coverage = report.get("coverage") or {}
    print(f"\ncoverage: {coverage.get('scanned', 0)}/{coverage.get('approved', 0)} scanned · "
          f"{coverage.get('no_adapter', 0)} no adapter · {coverage.get('unreachable', 0)} unreachable")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-days", type=int, default=7)
    ap.add_argument("--company", choices=sorted(BOARDS), help="scan one approved company board")
    ap.add_argument("--all", action="store_true", help="scan every approved board with bounded concurrency")
    ap.add_argument("--baseline", action="store_true", help="one-time 30-day baseline when no snapshot exists")
    ap.add_argument("--resume-from", default="",
                    help="comma-separated company keys to resume after an interrupted full scan")
    ap.add_argument("--focus", choices=ROLE_FOCI, default=DEFAULT_FOCUS,
                    help="selected keyword focus (default: ivi)")
    ap.add_argument("--probe", action="store_true", help="only report reachable boards")
    ap.add_argument("--verbose", action="store_true", help="show filtered-out fresh roles too")
    ap.add_argument("--json", action="store_true", help="emit machine-readable results")
    args = ap.parse_args()

    if not args.company and not args.all and not args.probe:
        ap.error("--company is required for a single scan; use --all for a full scan or --probe for board availability")
    if args.baseline and not args.all:
        ap.error("--baseline applies only to --all")

    if args.all:
        max_days = 30 if args.baseline else args.max_days
        resume = [item.strip() for item in args.resume_from.split(",") if item.strip()]
        report = scan_all(args.focus, max_days, args.baseline, resume)
    else:
        max_days = args.max_days
        keys = [args.company] if args.company else sorted(BOARDS)
        entries = []
        for key in keys:
            entry = scan_company(key, key, args.focus, max_days, False)
            if args.probe:
                entry["candidates"] = []
                entry["ambiguous"] = []
                entry["postings"] = []
            entries.append(entry)
        report = {
            "date": date.today().isoformat(), "focus": args.focus, "max_days": max_days,
            "baseline": False, "mode": "company" if args.company else "probe",
            "companies": entries,
        }

    if args.json:
        print(json.dumps(report, separators=(",", ":")))
    elif args.all:
        _print_report(report, args.verbose)
    else:
        for entry in report["companies"]:
            name = entry.get("company") or entry["key"]
            if entry["status"] == "no_adapter":
                print(f"  {name:<28} NO AUTOMATED SCAN ADAPTER")
            elif entry["status"] == "unreachable":
                print(f"  {name:<28} UNREACHABLE")
            else:
                print(f"  --- {name} ---")
                for row in entry["candidates"] + entry["ambiguous"]:
                    print(f"    {row['title'][:78]} | {row['location'][:40]} | {row['url']}")
        if args.verbose:
            for entry in report["companies"]:
                for row in entry.get("rejected", []):
                    print(f"    out({row['reason']}): {row['title'][:70]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
