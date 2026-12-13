#!/usr/bin/env python
"""Fetch the full JD for one specific scanner candidate. Never searches or browses broadly."""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import jd_gates
except ImportError:  # pragma: no cover - scanner is always run from its folder
    jd_gates = None
try:
    import jd_quality
except ImportError:  # pragma: no cover - scanner is always run from its folder
    jd_quality = None

TIMEOUT = 25
RETRY_STATUS = {429, 503}
RETRY_ATTEMPTS = 3          # first try plus two retries
RETRY_AFTER_MAX = 30.0
RETRY_DEFAULT_WAIT = 10.0
UA = "job-agent/1.0 (+local automation; targeted JD fetch only)"

_HOST_LOCKS: dict[str, threading.Lock] = {}
_HOST_GUARD = threading.Lock()


class TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip_depth += 1
        elif tag in {"p", "br", "li", "div", "h1", "h2", "h3", "tr"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip_depth:
            self.skip_depth -= 1
        elif tag in {"p", "li", "div", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip_depth:
            self.parts.append(data)

    def text(self):
        raw = "".join(self.parts)
        raw = html.unescape(raw).replace("\xa0", " ")
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.splitlines()]
        return "\n".join(line for line in lines if line)


class MainText(HTMLParser):
    """Posting-page body: drop chrome, prefer main/article, else the largest block."""

    SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "header", "footer", "aside",
                 "form"}
    BLOCK_TAGS = {"p", "li", "div", "section", "article", "main", "h1", "h2", "h3",
                  "tr", "td"}
    VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
                 "param", "source", "track", "wbr"}
    BAD_TOKENS = {"cookie", "consent", "banner", "nav", "menu", "footer", "header", "popup",
                  "modal"}
    MODAL_ROLES = {"dialog", "alertdialog"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.states: list[tuple[str, str]] = []
        self.skip_count = 0
        self.deferred: list[dict] = []
        self.all_parts: list[str] = []
        self.main_parts: list[str] = []
        self.main_count = 0
        self.blocks: list[list] = []
        self.finished: list[str] = []
        self.chrome_max = self._chrome_limit()

    @staticmethod
    def _chrome_limit() -> int:
        scan = {}
        if jd_quality is not None:
            try:
                scan = jd_quality.scan_config()
            except Exception:  # a broken config must not stop extraction
                scan = {}
        try:
            return int(scan.get("page_main_chrome_max_chars", 1500) or 1500)
        except (TypeError, ValueError):
            return 1500

    def _chrome(self, attrs) -> bool:
        for name, value in attrs:
            if name in {"id", "class"} and value:
                lowered = value.lower()
                if any(token in lowered for token in self.BAD_TOKENS):
                    return True
        return False

    @classmethod
    def _modal(cls, attrs) -> bool:
        for name, value in attrs:
            if name == "role" and (value or "").strip().lower() in cls.MODAL_ROLES:
                return True
            if name == "aria-modal" and (value or "").strip().lower() == "true":
                return True
        return False

    def _write(self, text: str) -> None:
        if not text or self.skip_count:
            return
        if self.deferred:
            self.deferred[-1]["parts"].append(text)
            return
        self.all_parts.append(text)
        if self.main_count:
            self.main_parts.append(text)
        for block in self.blocks:
            block[1].append(text)

    def handle_starttag(self, tag, attrs):
        if tag in self.VOID_TAGS:
            if tag in {"br", "hr"}:
                self._write("\n")
            return
        if self.skip_count or tag in self.SKIP_TAGS:
            self.states.append((tag, "skip"))
            self.skip_count += 1
            return
        if self._chrome(attrs):
            frame = {"parts": [], "modal": self._modal(attrs), "has_main": False}
            self.states.append((tag, "defer"))
            self.deferred.append(frame)
            return
        self.states.append((tag, "open"))
        if tag in {"main", "article"}:
            if self.deferred:
                for frame in self.deferred:
                    frame["has_main"] = True
            else:
                self.main_count += 1
        if not self.deferred and tag in self.BLOCK_TAGS:
            self.blocks.append([tag, []])
        if tag in {"p", "br", "li", "div", "section", "article", "main", "h1", "h2",
                   "h3", "tr"}:
            self._write("\n")

    def _keep(self, frame: dict) -> None:
        text = _clean("".join(frame["parts"]))
        if frame.get("modal") or len(text) < self.chrome_max:
            return
        if self.deferred:
            self.deferred[-1]["parts"].append(text)
            if frame.get("has_main"):
                self.deferred[-1]["has_main"] = True
            return
        self._write(text)
        if frame.get("has_main"):
            self.main_parts.append(text)
        else:
            self.finished.append(text)

    def handle_endtag(self, tag):
        index = None
        for position in range(len(self.states) - 1, -1, -1):
            if self.states[position][0] == tag:
                index = position
                break
        if index is None:
            return
        closing = self.states[index:]
        del self.states[index:]
        for name, kind in reversed(closing):
            if kind == "skip":
                self.skip_count = max(0, self.skip_count - 1)
                continue
            if kind == "defer":
                if self.deferred:
                    self._keep(self.deferred.pop())
                continue
            if name in {"main", "article"} and self.main_count:
                self.main_count -= 1
            if name in {"p", "li", "div"}:
                self._write("\n")
            if self.blocks and self.blocks[-1][0] == name:
                _tag, parts = self.blocks.pop()
                text = _clean("".join(parts))
                if text and not self.deferred:
                    self.finished.append(text)

    def handle_data(self, data):
        if self.skip_count:
            return
        self._write(data)

    def text(self) -> str:
        main_text = _clean("".join(self.main_parts))
        if main_text:
            return main_text
        if self.finished:
            return max(self.finished, key=len)
        return _clean("".join(self.all_parts))


def _clean(raw: str) -> str:
    raw = html.unescape(str(raw or "")).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.splitlines()]
    return "\n".join(line for line in lines if line)


def _host_lock(host: str) -> threading.Lock:
    with _HOST_GUARD:
        lock = _HOST_LOCKS.get(host)
        if lock is None:
            lock = threading.Lock()
            _HOST_LOCKS[host] = lock
        return lock


def _retry_after(headers) -> float | None:
    value = headers.get("Retry-After") if headers else None
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


def get(url: str) -> str:
    """One host at a time; 429/503 waits for Retry-After and retries at most twice."""
    host = (urllib.parse.urlparse(url).netloc or "").lower()
    with _host_lock(host):
        for attempt in range(RETRY_ATTEMPTS):
            request = urllib.request.Request(url, headers={"User-Agent": UA})
            try:
                with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                    charset = response.headers.get_content_charset() or "utf-8"
                    return response.read().decode(charset, errors="replace")
            except urllib.error.HTTPError as error:
                if error.code in RETRY_STATUS and attempt + 1 < RETRY_ATTEMPTS:
                    wait = _retry_after(error.headers)
                    time.sleep(min(RETRY_AFTER_MAX,
                                   RETRY_DEFAULT_WAIT if wait is None else wait))
                    continue
                raise
    raise ValueError("request failed")


def get_json(url: str):
    return json.loads(get(url))


def clean_html(markup: str) -> str:
    parser = TextExtractor()
    parser.feed(markup)
    return parser.text()


def board_type(url: str) -> str:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    for name, needle in (
        ("greenhouse", "greenhouse"),
        ("lever", "lever.co"),
        ("ashby", "ashbyhq.com"),
        ("smartrecruiters", "smartrecruiters.com"),
        ("workday", "myworkdayjobs.com"),
    ):
        if needle in host:
            return name
    return "company-site"


def api_url(url: str, kind: str | None = None) -> str | None:
    kind = kind or board_type(url)
    parsed = urllib.parse.urlparse(url)
    parts = [p for p in parsed.path.split("/") if p]
    if kind == "greenhouse" and len(parts) >= 2:
        if len(parts) >= 3 and parts[1] == "jobs":
            return f"https://boards-api.greenhouse.io/v1/boards/{parts[0]}/jobs/{parts[2]}?content=true"
        return f"https://boards-api.greenhouse.io/v1/boards/{parts[0]}/jobs/{parts[1]}?content=true"
    if kind == "lever" and len(parts) >= 2:
        return f"https://api.lever.co/v0/postings/{parts[0]}/{parts[1]}?mode=json"
    if kind == "smartrecruiters" and len(parts) >= 2:
        return f"https://api.smartrecruiters.com/v1/companies/{parts[0]}/postings/{parts[1]}"
    if kind == "workday" and "job" in parts:
        index = parts.index("job")
        site = parts[index - 1] if index >= 1 else ""
        tenant = (parsed.netloc or "").split(".")[0]
        rest = "/".join(parts[index:])
        if site and rest:
            return f"https://{parsed.netloc}/wday/cxs/{tenant}/{site}/{rest}"
    return None


def _field(payload, *names):
    for name in names:
        value = payload.get(name) if isinstance(payload, dict) else None
        if value:
            return str(value)
    return ""


def _sections_text(sections) -> str:
    if isinstance(sections, dict):
        pairs = [sections[key] for key in sections]
    elif isinstance(sections, list):
        pairs = sections
    else:
        return ""
    blocks = []
    for section in pairs:
        if isinstance(section, dict):
            title = str(section.get("title") or "").strip()
            text = str(section.get("text") or section.get("description") or "").strip()
            if text:
                blocks.append(f"{title}\n{text}" if title else text)
    return "\n".join(blocks)


def _to_text(body: str) -> str:
    text = clean_html(body) if "<" in body else body
    if "&lt;" in text or "&amp;" in text:
        decoded = html.unescape(text)
        text = clean_html(decoded) if "<" in decoded else decoded
    return text


def extract(payload, url: str, kind: str) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("JD API returned an unexpected payload")
    title = _field(payload, "title", "name", "text")
    body = _field(payload, "content", "descriptionHtml", "description_html", "descriptionPlain",
                  "description", "details")
    if not body:
        body = _sections_text((payload.get("jobAd") or {}).get("sections")
                              if isinstance(payload.get("jobAd"), dict) else None)
    if not body:
        body = _sections_text(payload.get("sections"))
    if not body and isinstance(payload.get("jobPostingInfo"), dict):
        body = str(payload["jobPostingInfo"].get("jobDescription") or "")
    text = _to_text(body)
    return {"ok": True, "url": url, "board_type": kind, "title": title, "text": text,
            "chars": len(text), **screen(text)}


def screen(text: str) -> dict:
    """Visa/eligibility screen for a fetched JD (explicit restrictions only)."""
    if jd_gates is None:
        return {"restricted": False, "visa_sponsorship": "Not sure"}
    result = jd_gates.posting_screen(text)
    return {"restricted": not result["pass"], "restriction": result["reason"],
            "visa_sponsorship": result["visa_sponsorship"]}


LD_JSON = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.I | re.S)
APP_JSON = re.compile(
    r'<script[^>]+type=["\']application/json["\'][^>]*>(.*?)</script>', re.I | re.S)


def _is_jobposting(node: dict) -> bool:
    kind = node.get("@type")
    if isinstance(kind, list):
        return any(str(item).lower() == "jobposting" for item in kind)
    return str(kind).lower() == "jobposting"


def _find_jobposting(node):
    if isinstance(node, dict):
        if _is_jobposting(node):
            return node
        for value in node.values():
            found = _find_jobposting(value)
            if found:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _find_jobposting(item)
            if found:
                return found
    return None


def from_json_ld(markup: str) -> dict | None:
    for block in LD_JSON.findall(str(markup or "")):
        try:
            payload = json.loads(block)
        except ValueError:
            continue
        posting = _find_jobposting(payload)
        if posting and posting.get("description"):
            return {"title": str(posting.get("title") or ""),
                    "text": _to_text(str(posting.get("description") or ""))}
    return None


def _longest_description(node) -> str:
    best = ""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "description" and isinstance(value, str):
                if len(value) > len(best):
                    best = value
            else:
                found = _longest_description(value)
                if len(found) > len(best):
                    best = found
    elif isinstance(node, list):
        for item in node:
            found = _longest_description(item)
            if len(found) > len(best):
                best = found
    return best


def from_page_json(markup: str) -> dict | None:
    for block in APP_JSON.findall(str(markup or "")):
        try:
            payload = json.loads(block)
        except ValueError:
            continue
        body = _longest_description(payload)
        if body:
            return {"title": "", "text": _to_text(body)}
    return None


def from_page_main(markup: str) -> dict | None:
    parser = MainText()
    try:
        parser.feed(str(markup or ""))
    except Exception:  # malformed markup: keep whatever was parsed
        pass
    text = parser.text()
    if not text:
        return None
    title = ""
    match = re.search(r"<title[^>]*>(.*?)</title>", str(markup or ""), re.I | re.S)
    if match:
        title = html.unescape(re.sub(r"\s+", " ", match.group(1))).strip()
    return {"title": title, "text": text}


def _quality(text: str) -> tuple[bool, list[str]]:
    if jd_quality is None:  # pragma: no cover - module ships next to this file
        return True, []
    return jd_quality.jd_quality(text)


def _result(url: str, kind: str, method: str, title: str, text: str) -> dict:
    return {"ok": True, "url": url, "board_type": kind, "method": method, "title": title,
            "text": text, "chars": len(text), **screen(text)}


def fetch(url: str, kind: str | None = None) -> dict:
    if isinstance(kind, dict):
        kind = str(kind.get("type") or "") or None
    kind = kind or board_type(url)
    tried: list[str] = []

    api = api_url(url, kind)
    if api:
        try:
            result = extract(get_json(api), url, kind)
            ok, reasons = _quality(result["text"])
            if ok:
                return _result(url, kind, "api", result.get("title", ""), result["text"])
            tried.append("api: " + "; ".join(reasons))
        except Exception as error:
            tried.append(f"api: {error}")

    try:
        markup = get(url)
    except Exception as error:
        return {"ok": False, "url": url, "board_type": kind, "method": "",
                "error": str(error), "attempts": tried}
    for method, extractor in (("json-ld", from_json_ld), ("page-json", from_page_json),
                              ("page-main", from_page_main)):
        try:
            candidate = extractor(markup)
        except Exception as error:  # one bad block must not lose the page
            tried.append(f"{method}: {error}")
            continue
        if not candidate or not candidate.get("text"):
            continue
        ok, reasons = _quality(candidate["text"])
        if ok:
            return _result(url, kind, method, candidate.get("title", ""), candidate["text"])
        tried.append(f"{method}: " + "; ".join(reasons))
    error = ("extraction suspect: " + " | ".join(tried)) if tried \
        else "no readable JD text on the page"
    return {"ok": False, "url": url, "board_type": kind, "method": "", "error": error,
            "attempts": tried}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="exact candidate URL from fresh_scan.py")
    parser.add_argument("--board-type", choices=("greenhouse", "lever", "ashby", "smartrecruiters", "workday", "company-site"),
                        default=None, help="override the detected ATS type")
    args = parser.parse_args(argv)
    result = fetch(args.url, args.board_type)
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
