#!/usr/bin/env python
"""JD-driven scoring for the scan pipeline (Part C).

Pure functions plus a small JD provider. Nothing here writes scan state; the caller
(fresh_scan on the next part, or replay_scan.py) owns persistence.

Pipeline per posting:
  1 US location -> 2 posted within scan.max_age_days -> 3 visa screen -> 4 excluded title
  word -> 5 loose title gate -> 6 duplicate -> JD -> score -> tier.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for helper in ("scripts/runtime", "scripts/scan", "scripts/profile"):
    path = str(ROOT / helper)
    if path not in sys.path:
        sys.path.insert(0, path)

from paths import DATA  # noqa: E402

import discovery  # noqa: E402
import fetch_jd  # noqa: E402
import jd_gates  # noqa: E402
import jd_quality as _jd_quality  # noqa: E402
import build_career_profile as resume_terms  # noqa: E402  (same extractor as B2)

PROFILE_PATH = DATA / "profile" / "career-profile.json"
CACHE_DIR = DATA / "discovery" / "jd-cache"
ATTEMPTS_PATH = DATA / "discovery" / "jd-attempts.json"
JD_MAX_ATTEMPTS = 3
JD_RETRY_MAX_AGE_DAYS = 14
GEO_PATH = ROOT / "config" / "geo.json"
_GEOMOD = {"payload": None}

# Words that turn a requirement line into prose rather than a term.
PHRASE_STOP = {"of", "in", "with", "and", "the", "for", "to", "a", "an", "or", "on", "by",
               "years", "year", "experience", "knowledge", "ability", "familiarity",
               "understanding", "degree", "minimum", "preferred", "required", "plus",
               "we", "our", "you", "your", "they", "their", "it", "this", "that",
               "build", "work", "team", "role", "company", "join", "help", "make",
               "use", "using", "strong", "good", "excellent"}

# "Above my band" words for the seniority penalty (kept senior). Manager/director are
# hard-excluded earlier through want.excluded_roles.
SENIORITY_WORDS = ("principal", "staff", "lead", "manager", "director", "head of", "vp",
                   "chief", "supervisor", "distinguished", "fellow")

REQUIREMENT_CUE = re.compile(
    r"\b(requirements?|qualifications?|what you.?ll need|what you need|what we.?re looking for|"
    r"your skills|skills? & abilities|about you|you have|must have|minimum|preferred)\b", re.I)
CONTENT_CUE = re.compile(
    r"^(about the (position|role|team)|what you.?ll do|what you will do|key responsibilities|"
    r"responsibilities|the role|position overview|job description|role overview)\b", re.I)
FOOTER_CUE = re.compile(
    r"^(about (gm|us|the company|culture)|why join|equal|non-discrimination|accommodations|"
    r"apply now|related jobs|privacy|terms|benefits|compensation)\b", re.I)
SECTION_STOP = re.compile(
    r"^(responsibilities|what you.?ll do|what you will do|about us|about the team|about \w+|"
    r"benefits?|compensation|perks|equal opportunity|eeo|privacy|how to apply|apply now|"
    r"related jobs|location|travel|why join)\b", re.I)


def jd_quality(text: str) -> tuple[bool, list[str]]:
    """(ok, reasons) for one JD text; the rules live in scripts/scan/jd_quality.py."""
    return _jd_quality.jd_quality(text)


def load_profile(path: Path | None = None) -> dict:
    path = Path(path) if path else PROFILE_PATH
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def load_geo() -> dict:
    if _GEOMOD["payload"] is None:
        try:
            payload = json.loads(GEO_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {}
        _GEOMOD["payload"] = payload if isinstance(payload, dict) else {}
    return _GEOMOD["payload"]


def fold(text: str) -> str:
    """Lowercase and strip diacritics so 'Karnātaka' matches 'karnataka'."""
    import unicodedata

    text = unicodedata.normalize("NFKD", str(text or "").lower())
    return "".join(char for char in text if not unicodedata.combining(char))


def has_us_marker(text: str, geo: dict | None = None) -> bool:
    geo = geo or load_geo()
    folded = fold(text)
    for marker in geo.get("us_markers") or []:
        marker = fold(marker)
        if marker and term_pattern(marker).search(folded):
            return True
    for abbreviation in geo.get("us_state_abbreviations") or []:
        if re.search(r",\s*" + re.escape(abbreviation) + r"\b", str(text or "")):
            return True
    return False


def non_us_hits(text: str, geo: dict | None = None) -> list[str]:
    geo = geo or load_geo()
    folded = fold(text)
    hits = []
    for key in ("non_us_countries", "non_us_places"):
        for place in geo.get(key) or []:
            place = fold(place)
            if place and term_pattern(place).search(folded):
                hits.append(place)
    return sorted(set(hits))


def location_gate(location: str) -> tuple[bool, bool, str]:
    """(allowed, location_unknown, reason) for the listing location."""
    text = str(location or "").strip()
    if not text:
        return True, True, ""
    if has_us_marker(text):
        return True, False, ""
    if fold(text) == "remote":
        return True, True, ""
    if non_us_hits(text):
        return False, False, "non-US (listing)"
    return True, True, ""


def jd_location_gate(jd: str) -> tuple[bool, bool, str]:
    """(allowed, multi_location, reason) from the first 800 chars plus explicit Location lines."""
    text = str(jd or "")
    head = text[:800]
    for line in text.splitlines():
        if re.match(r"\s*(location|locations|based in|work location)\s*:", line, re.I):
            head += "\n" + line
    us = has_us_marker(head)
    non_us = non_us_hits(head)
    if non_us and not us:
        return False, False, "non-US (JD)"
    return True, bool(non_us and us), ""


def requirement_stoplist() -> set[str]:
    """Part 2: requirement words that are not skills (lowercase, normalized)."""
    scan = _jd_quality.scan_config()
    return {str(term).strip().lower() for term in scan.get("requirement_stoplist") or []
            if str(term).strip()}


def _geo_terms() -> set[str]:
    geo = load_geo()
    values = []
    for key in ("us_markers", "non_us_places", "us_state_abbreviations"):
        values.extend(geo.get(key) or [])
    return {fold(str(value)) for value in values if str(value).strip()}


def _known_terms(profile: dict) -> set[str]:
    alias_map = aliases(profile)
    known = {normalise(row.get("term"), alias_map) for row in profile.get("have") or []}
    for theme in (profile.get("vocabulary") or {}).get("themes") or []:
        for group in ("core", "supporting"):
            known |= {normalise(row.get("term"), alias_map) for row in theme.get(group) or []}
    known.discard("")
    return known


def term_allowed(term: str, company: str, profile: dict, stoplist: set[str] | None = None,
                 places: set[str] | None = None) -> bool:
    """Part 2.2: drop requirement terms that are education, location, company or filler."""
    lowered = str(term or "").strip().lower()
    if not lowered:
        return False
    stoplist = requirement_stoplist() if stoplist is None else stoplist
    if lowered in stoplist:
        return False
    if "$" in lowered or "#" in lowered:
        return False
    if re.fullmatch(r"\d+", lowered):
        return False
    if lowered.endswith(":"):
        return False
    company_key = normalise(company or "")
    if company_key and (lowered == company_key or company_key in lowered):
        return False
    company_words = {word for word in re.split(r"[^a-z0-9]+", company_key) if len(word) >= 4}
    if lowered in company_words and lowered not in _known_terms(profile):
        return False
    places = _geo_terms() if places is None else places
    if fold(lowered) in places:
        return False
    if len(lowered) < 3 and lowered not in _known_terms(profile):
        return False
    return True


def aliases(profile: dict) -> dict[str, str]:
    values = profile.get("aliases") if isinstance(profile.get("aliases"), dict) else {}
    return {str(key).lower(): str(value).lower() for key, value in values.items()}


def normalise(text: str, alias_map: dict[str, str] | None = None) -> str:
    text = str(text or "").lower()
    for source, target in sorted((alias_map or {}).items(), key=lambda kv: -len(kv[0])):
        if source and source != target:
            text = re.sub(r"(?<![a-z0-9])" + re.escape(source) + r"(?![a-z0-9])", target, text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def term_pattern(term: str) -> re.Pattern:
    return re.compile(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])")


def find_terms(text: str, terms: dict[str, float]) -> list[tuple[str, float]]:
    lowered = str(text or "").lower()
    hits = []
    for term, weight in terms.items():
        if term and term_pattern(term).search(lowered):
            hits.append((term, weight))
    return hits


def scoring_terms(profile: dict) -> dict[str, float]:
    """Theme weights, restricted to terms the user asked for or the resume proves."""
    alias_map = aliases(profile)
    have = {normalise(row.get("term"), alias_map) for row in profile.get("have") or []}
    user = {normalise(row.get("term"), alias_map)
            for row in (profile.get("want") or {}).get("target_terms") or []
            if str(row.get("source") or "") == "user"}
    allowed = have | user
    weights: dict[str, float] = {}
    for theme in (profile.get("vocabulary") or {}).get("themes") or []:
        for group, weight in (("core", 3.0), ("supporting", 1.0)):
            for row in theme.get(group) or []:
                term = normalise(row.get("term"), alias_map)
                if term in allowed:
                    weights[term] = max(weights.get(term, 0.0), float(row.get("weight") or weight))
    return weights


def core_terms(profile: dict) -> set[str]:
    alias_map = aliases(profile)
    return {normalise(row.get("term"), alias_map)
            for theme in (profile.get("vocabulary") or {}).get("themes") or []
            for row in theme.get("core") or []}


def negative_terms(profile: dict) -> set[str]:
    alias_map = aliases(profile)
    return {normalise(term, alias_map)
            for term in (profile.get("vocabulary") or {}).get("negative") or []}


def excluded_title_words(profile: dict) -> list[str]:
    words = []
    for role in (profile.get("want") or {}).get("excluded_roles") or []:
        role = str(role).strip().lower()
        if not role or role == "non-us" or role.startswith("pure ") or "/" in role:
            continue
        words.append(role)
    if any("manufacturing" in word for word in words):
        words.append("manufacturing")
    return sorted(set(words), key=len, reverse=True)


def _title_lists() -> dict:
    scan = _jd_quality.scan_config()
    return {key: [str(term).strip().lower() for term in scan.get(key) or [] if str(term).strip()]
            for key in ("title_terms", "on_target_title_terms", "above_band_title_terms",
                        "title_negative_terms")}


def _whole_word(term: str, text: str) -> bool:
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text))


def title_gate(title: str, profile: dict) -> str:
    """Empty string means pass; otherwise the rejection reason.

    Order (Part 4.2): existing excluded roles, above band, excluded domain, then the
    positive gate: any title_term, or "integration" together with an on-target term.
    """
    lowered = str(title or "").lower()
    matches = []
    for word in excluded_title_words(profile):
        found = re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", lowered)
        if found:
            matches.append((found.start(), word))
    if matches:
        return f"exclude:{min(matches)[1]}"
    lists = _title_lists()
    if any(_whole_word(term, lowered) for term in lists["above_band_title_terms"]):
        return "above band"
    if any(_whole_word(term, lowered) for term in lists["title_negative_terms"]):
        return "excluded domain (title)"
    if any(_whole_word(term, lowered) for term in lists["title_terms"]):
        return ""
    if "integration" in lowered and any(_whole_word(term, lowered)
                                        for term in lists["on_target_title_terms"]):
        return ""
    return "title-not-test"


def age_ok(posted: str, max_days: int) -> tuple[bool, str]:
    if not posted:
        return False, "no-date"
    try:
        age = (date.today() - date.fromisoformat(str(posted)[:10])).days
    except ValueError:
        return False, "no-date"
    if age < 0:
        age = 0
    return age <= max_days, "stale" if age > max_days else ""


def job_body(jd: str) -> str:
    """Drop the site chrome around the posting (nav, cookie banner, footer).

    The fetcher returns the whole page for company sites; the job content sits between a
    content heading and the footer. Falls back to the full text when no cue is found.
    """
    lines = [line.strip() for line in str(jd or "").splitlines() if line.strip()]
    start = next((index for index, line in enumerate(lines) if CONTENT_CUE.search(line)), 0)
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if FOOTER_CUE.search(lines[index]):
            end = index
            break
    return "\n".join(lines[start:end])


def requirement_text(jd: str) -> str:
    lines = [line.strip() for line in job_body(jd).splitlines() if line.strip()]
    start = None
    for index, line in enumerate(lines):
        words = line.split()
        if (len(line) <= 70 and len(words) <= 10 and REQUIREMENT_CUE.search(line)
                and not line.endswith('.') and not SECTION_STOP.search(line)):
            start = index + 1
            break
    if start is None:
        return "\n".join(lines)
    collected = []
    for line in lines[start:]:
        candidate = re.sub(r"^\s*(?:[-*•▸\u2022]|\d+[.)])\s*", "", line)
        if len(candidate) <= 70 and SECTION_STOP.search(candidate):
            break
        collected.append(line)
    return "\n".join(collected).strip()


def requirement_terms(jd: str, profile: dict, company: str = "") -> list[tuple[str, int]]:
    """Term-like phrases from the JD requirements, in JD order.

    Uses the same splitter and token regex as the resume extractor, but keeps phrases short
    and free of prose words (a bullet such as "5+ years of ADAS validation experience"
    contributes ADAS, not the whole sentence).
    """
    alias_map = aliases(profile)
    stoplist = requirement_stoplist()
    places = _geo_terms()
    text = requirement_text(jd)
    lowered = text.lower()
    found: dict[str, int] = {}
    for line in text.splitlines():
        cleaned = re.sub(r"^\s*(?:[-*•▸\u2022]|\d+[.)])\s*", "", line)
        for item in resume_terms.split_items(cleaned):
            item = item.strip(" .()[]")
            words = item.split()
            if not words or len(words) > 3 or len(item) > 40:
                continue
            if {word.lower().strip(".,();:") for word in words} & PHRASE_STOP:
                continue
            term = normalise(item, alias_map)
            if 1 < len(term) <= 60 and term not in found:
                position = lowered.find(term)
                if position >= 0:
                    found[term] = position
        for token in resume_terms.TOKEN.findall(cleaned):
            if (len(token) < 2 or token in resume_terms.STOPWORDS
                    or re.fullmatch(r"(19|20)\d{2}", token)
                    or not resume_terms.looks_like_tool(token)):
                continue
            term = normalise(token, alias_map)
            position = lowered.find(token.lower())
            if term and position >= 0 and term not in found:
                found[term] = position
    # "iso" and "sotif" should not double-count alongside "iso 26262" / "sotif testing".
    terms = sorted(found, key=lambda term: found[term])
    kept = []
    for term in terms:
        if any(term != other and term_pattern(term).search(other) for other in terms):
            continue
        if not term_allowed(term, company, profile, stoplist, places):
            continue
        kept.append(term)
    return [(term, found[term]) for term in kept]


def evidence_sentences(jd: str, matched: list[tuple[str, float]], limit: int = 5) -> list[str]:
    if not matched:
        return []
    weights = dict(matched)
    text = str(jd or "").strip()
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", text)
                 if part.strip()]
    ranked = []
    for sentence in sentences:
        lowered = sentence.lower()
        score = sum(weight for term, weight in weights.items()
                    if term_pattern(term).search(lowered))
        if score:
            ranked.append((score, len(ranked), sentence))
    ranked.sort(key=lambda row: (-row[0], row[1]))
    out = []
    for _score, _index, sentence in ranked[:limit]:
        words = sentence.split()
        out.append(" ".join(words[:25]))
    return out


def tier_for(score: float, overlap: float | None, alignment: float, scoring: dict) -> str:
    """Part 1 tiers: on-target is set by alignment; overlap only gates Strong."""
    tiers = scoring.get("tiers") or {}
    on_target = alignment >= float(tiers.get("alignment_on_target_min", 60))
    if (on_target and overlap is not None
            and overlap >= float(tiers.get("strong_min_overlap", 50))
            and score >= float(tiers.get("strong_min_score", 55))):
        return "Strong"
    if on_target and score >= float(tiers.get("stretch_min_score", 40)):
        return "Stretch"
    if not on_target and score >= float(tiers.get("adjacent_min_score", 40)):
        return "Adjacent"
    if score >= float(tiers.get("near_miss_min_score", 30)):
        return "near_miss"
    return "rejected"


def score_text(title: str, jd: str, profile: dict, scoring: dict,
               requirements: bool = True, company: str = "") -> dict:
    """Alignment/overlap/score/penalties/gaps/evidence for one posting."""
    alias_map = aliases(profile)
    weights = scoring_terms(profile)
    text = normalise(jd, alias_map)
    stoplist = requirement_stoplist()
    places = _geo_terms()
    matched = sorted((row for row in find_terms(text, weights)
                      if term_allowed(row[0], company, profile, stoplist, places)),
                     key=lambda row: -row[1])
    alignment = min(100.0, 100.0 * sum(weight for _term, weight in matched)
                    / float(scoring.get("alignment_saturation", 12)))

    have = {normalise(row.get("term"), alias_map) for row in profile.get("have") or []}

    def covered(term: str) -> bool:
        if term in have:
            return True
        pattern = term_pattern(term)
        return any(pattern.search(item) for item in have)

    req = requirement_terms(jd, profile, company) if requirements else []
    req_terms = [term for term, _pos in req]
    overlap = None
    if len(req_terms) >= 3:
        overlap = 100.0 * len([term for term in req_terms if covered(term)]) / len(req_terms)

    base = (float(scoring.get("w_alignment", 0.55)) * alignment
            + float(scoring.get("w_overlap", 0.45)) * overlap) if overlap is not None else alignment

    negatives = negative_terms(profile)
    negative_hits = {term for term in negatives if term_pattern(term).search(text)}
    core_hits = {term for term in core_terms(profile) if term_pattern(term).search(text)}
    penalty = 0.0
    penalties = []
    if len(negative_hits) >= 3 and len(negative_hits) > len(core_hits):
        penalty += float(scoring.get("penalty_negative_vocab", 15))
        penalties.append("negative-vocabulary")
    lowered_title = str(title or "").lower()
    if any(re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", lowered_title)
           for word in SENIORITY_WORDS):
        penalty += float(scoring.get("penalty_seniority", 20))
        penalties.append("seniority")

    score = int(round(max(0.0, min(100.0, base - penalty))))
    gaps = [term for term in req_terms if not covered(term)][:5]
    matched_terms = {term for term, _weight in matched}
    theme_names = []
    for theme in (profile.get("vocabulary") or {}).get("themes") or []:
        terms = [normalise(row.get("term"), alias_map)
                 for group in ("core", "supporting") for row in theme.get(group) or []]
        if any(term in matched_terms for term in terms if term):
            theme_names.append(str(theme.get("name") or ""))
    return {
        "score": score,
        "alignment": round(alignment, 1),
        "overlap": None if overlap is None else round(overlap, 1),
        "matched": [term for term, _weight in matched[:8]],
        "gaps": gaps,
        "evidence": evidence_sentences(jd, matched),
        "penalties": penalties,
        "themes": [name for name in theme_names if name],
        "limited_evidence": overlap is None,
    }


class JdProvider:
    """Listing text first, then a URL cache, then fetch_jd with a per-scan cap."""

    def __init__(self, min_chars: int, cap: int, cache_dir: Path | None = None,
                 attempts_path: Path | None = None):
        self.min_chars = int(min_chars)
        self.cap = int(cap)
        self.cache_dir = Path(cache_dir) if cache_dir else CACHE_DIR
        self.attempts_path = Path(attempts_path) if attempts_path else ATTEMPTS_PATH
        self.fetched = 0
        self.counts = {"listing": 0, "cached": 0, "fetched": 0, "skipped_cap": 0,
                       "unavailable": 0}
        self.attempts = self._load_attempts()
        self.meta: dict[str, dict] = {}

    def _load_attempts(self) -> dict:
        try:
            payload = json.loads(self.attempts_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def _save_attempts(self) -> None:
        try:
            self.attempts_path.parent.mkdir(parents=True, exist_ok=True)
            self.attempts_path.write_text(
                json.dumps(self.attempts, indent=1, sort_keys=True), encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _attempt_key(posting: dict) -> str:
        return str(posting.get("key") or posting.get("url") or "")

    def meta_for(self, posting: dict) -> dict:
        key = self._attempt_key(posting)
        return dict(self.meta.get(key) or self.meta.get(str(posting.get("url") or "")) or {})

    def _cache_path(self, url: str) -> Path:
        digest = hashlib.sha1(str(url).encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def _cache_payload(self, url: str) -> dict:
        try:
            payload = json.loads(self._cache_path(url).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def cached(self, url: str) -> str:
        text = str(self._cache_payload(url).get("text") or "")
        return text if len(text) >= self.min_chars else ""

    def store(self, url: str, text: str, method: str = "") -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._cache_path(url).write_text(json.dumps({
            "url": url, "chars": len(text), "text": text, "method": method,
            "at": date.today().isoformat()}, ensure_ascii=False), encoding="utf-8")

    @staticmethod
    def _age_days(posting: dict) -> int | None:
        posted = str(posting.get("posted") or "")[:10]
        if not posted:
            return None
        try:
            return (date.today() - date.fromisoformat(posted)).days
        except ValueError:
            return None

    def get(self, posting: dict) -> tuple[str, str]:
        """Return (jd_status, text). Status: listing | cached | fetched | unavailable."""
        url = str(posting.get("url") or "")
        key = self._attempt_key(posting)
        record = self.attempts.get(key) if isinstance(self.attempts.get(key), dict) else {}
        meta = {"method": "", "reason": "",
                "attempts": int(record.get("count") or 0)}
        self.meta[key] = meta
        if url:
            self.meta[url] = meta

        listing = str(posting.get("description") or "").strip()
        if len(listing) >= self.min_chars:
            ok, reasons = jd_quality(listing)
            if ok:
                self.counts["listing"] += 1
                meta["method"] = "api"
                return "listing", job_body(listing)
            meta["reason"] = "extraction suspect: " + "; ".join(reasons)
        if not url:
            self.counts["unavailable"] += 1
            meta["reason"] = meta["reason"] or "no URL"
            return "unavailable", ""

        payload = self._cache_payload(url)
        cached = str(payload.get("text") or "")
        if len(cached) >= self.min_chars:
            ok, reasons = jd_quality(cached)
            if ok:
                self.counts["cached"] += 1
                meta["method"] = str(payload.get("method") or "api")
                return "cached", job_body(cached)
            meta["reason"] = "extraction suspect: " + "; ".join(reasons)

        if self.fetched >= self.cap:
            self.counts["skipped_cap"] += 1
            self.counts["unavailable"] += 1
            meta["reason"] = meta["reason"] or "skipped by cap"
            return "unavailable", ""
        attempts = int(record.get("count") or 0)
        if attempts >= JD_MAX_ATTEMPTS:
            self.counts["unavailable"] += 1
            meta["reason"] = "retry limit (3 attempts)"
            return "unavailable", ""
        age = self._age_days(posting)
        if attempts and age is not None and age > JD_RETRY_MAX_AGE_DAYS:
            self.counts["unavailable"] += 1
            meta["reason"] = "outside retry window"
            return "unavailable", ""

        self.fetched += 1
        self.attempts[key] = {"count": attempts + 1, "at": date.today().isoformat(),
                              "url": url}
        meta["attempts"] = attempts + 1
        self._save_attempts()
        result = fetch_jd.fetch(url, posting.get("adapter") or None)
        text = str(result.get("text") or "") if result.get("ok") else ""
        method = str(result.get("method") or "") if result.get("ok") else ""
        if result.get("ok"):
            ok, reasons = jd_quality(text)
            if not ok:
                self.counts["unavailable"] += 1
                meta["reason"] = "extraction suspect: " + "; ".join(reasons)
                return "unavailable", ""
        if len(text) < self.min_chars:
            self.counts["unavailable"] += 1
            meta["reason"] = meta["reason"] or str(result.get("error") or "no readable text")
            return "unavailable", ""
        meta["method"] = method or "api"
        self.store(url, text, meta["method"])
        self.counts["fetched"] += 1
        return "fetched", job_body(text)


NON_CORE_CATEGORIES = {"semiconductor", "software_tools", "engineering_services"}


def short_jd_reason(reason: str) -> str:
    """Small grey label for a provisional candidate."""
    text = str(reason or "").strip()
    lowered = text.lower()
    if not text:
        return "no readable text"
    if "no url" in lowered:
        return "no URL"
    if "429" in lowered or "503" in lowered or "rate" in lowered:
        return "rate limited"
    if "extraction suspect" in lowered or "shorter than" in lowered \
            or "no readable" in lowered or "unreadable" in lowered:
        return "no readable text"
    if "timeout" in lowered or "timed out" in lowered:
        return "timeout"
    if "retry limit" in lowered:
        return "retry limit reached"
    if "outside retry window" in lowered:
        return "outside retry window"
    if "skipped by cap" in lowered:
        return "skipped by cap"
    if "404" in lowered:
        return "not found"
    return text[:60]


def evaluate(posting: dict, profile: dict, config: dict, provider: JdProvider,
             duplicate_index=None, first_seen=None) -> dict:
    """Run the C1 gates, then JD + score. Returns a candidate record or a rejection."""
    scan_cfg = config.get("scan") or {}
    scoring = config.get("scoring") or {}
    title = str(posting.get("title") or "").strip()
    location = str(posting.get("location") or "").strip()
    posted = str(posting.get("posted") or "")[:10]
    url = str(posting.get("url") or "")
    company = str(posting.get("company") or "")

    allowed, location_unknown, listing_reason = location_gate(location)
    if not allowed:
        return {"status": "rejected", "reason": listing_reason, "title": title,
                "company": company}

    first_seen_date = (first_seen or {}).get(str(posting.get("key") or ""), "")
    effective_date = posted or first_seen_date
    date_source = "posted" if posted else "first_seen"
    if effective_date:
        ok, reason = age_ok(effective_date, int(scan_cfg.get("max_age_days", 7)))
        if not ok:
            return {"status": "rejected", "reason": reason, "title": title, "company": company}
    screen = jd_gates.posting_screen(f"{title}\n{location}")
    if not screen.get("pass"):
        return {"status": "rejected", "reason": "visa-ineligible", "title": title,
                "company": company}
    reason = title_gate(title, profile)
    if reason:
        return {"status": "rejected", "reason": reason, "title": title, "company": company}

    if duplicate_index is not None and str(posting.get("key") or "") in duplicate_index:
        return {"status": "rejected", "reason": "skipped-by-user", "title": title,
                "company": company}
    duplicate, _possible, duplicate_reason = discovery._duplicate(
        company, title, str(posting.get("job_id") or ""), url, location)
    if duplicate:
        return {"status": "rejected", "reason": duplicate_reason or "duplicate",
                "title": title, "company": company}

    jd_status, jd_text = provider.get(posting)
    meta = provider.meta_for(posting) if hasattr(provider, "meta_for") else {}
    jd_method = str((meta or {}).get("method") or "")
    jd_attempts = int((meta or {}).get("attempts") or 0)
    jd_reason = short_jd_reason((meta or {}).get("reason")) if jd_status == "unavailable" else ""
    multi_location = False
    category = str(posting.get("category") or "")
    if category in {"semiconductor", "software_tools", "engineering_services"} \
            and jd_status != "unavailable":
        terms = [term for term in (scan_cfg.get("automotive_terms") or [])
                 if term_pattern(fold(term)).search(fold(jd_text))]
        if len(terms) < int(scan_cfg.get("automotive_min_terms", 2)):
            return {"status": "rejected", "reason": "not automotive", "title": title,
                    "company": company}
    if jd_status != "unavailable":
        jd_allowed, multi_location, jd_reason = jd_location_gate(jd_text)
        if not jd_allowed:
            return {"status": "rejected", "reason": jd_reason, "title": title,
                    "company": company}
    provisional = jd_status == "unavailable"
    if provisional and category in NON_CORE_CATEGORIES:
        return {"status": "rejected", "reason": "JD unavailable (non-core category)",
                "title": title, "company": company, "url": url, "jd_status": jd_status,
                "jd_method": jd_method, "jd_attempts": jd_attempts, "jd_reason": jd_reason}
    if provisional:
        title_text = f"{title}\n{location}\n{posting.get('description') or ''}"
        scored = score_text(title, title_text, profile, scoring, requirements=False,
                            company=company)
        tier = "Adjacent"
        scored["gaps"] = []
        scored["evidence"] = []
        scored["limited_evidence"] = True
    else:
        scored = score_text(title, jd_text, profile, scoring, company=company)
        tier = tier_for(scored["score"], scored["overlap"], scored["alignment"], scoring)

    if tier in {"rejected", "near_miss"}:
        return {"status": tier, "reason": "below threshold" if tier == "rejected" else "near miss",
                "title": title, "company": company, "posted": posted,
                "url": url, "location": location, "score": scored["score"],
                "alignment": scored["alignment"], "overlap": scored["overlap"],
                "jd_status": jd_status, "provisional": provisional,
                "jd_method": jd_method, "jd_attempts": jd_attempts, "jd_reason": jd_reason,
                "matched": scored["matched"], "gaps": scored["gaps"],
                "evidence": scored["evidence"], "themes": scored.get("themes") or []}

    key = posting.get("key") or hashlib.sha1(f"{company}|{title}|{url}".encode()).hexdigest()[:16]
    return {
        "status": "candidate",
        "key": key, "company": company, "title": title, "posted": effective_date,
        "url": url, "location": location, "location_unknown": location_unknown,
        "multi_location": multi_location, "date_source": date_source,
        "tier": tier, "score": scored["score"],
        "alignment": scored["alignment"], "overlap": scored["overlap"],
        "matched": scored["matched"], "gaps": scored["gaps"],
        "evidence": scored["evidence"], "jd_status": jd_status,
        "jd_method": jd_method, "jd_attempts": jd_attempts, "jd_reason": jd_reason,
        "provisional": provisional,
        "limited_evidence": scored["limited_evidence"],
        "penalties": scored["penalties"],
    }
