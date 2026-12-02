#!/usr/bin/env python
"""Fetch the full JD for one specific scanner candidate. Never searches or browses broadly."""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import jd_gates
except ImportError:  # pragma: no cover - scanner is always run from its folder
    jd_gates = None

TIMEOUT = 25
UA = "job-agent/1.0 (+local automation; targeted JD fetch only)"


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


def get(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")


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
    return None


def _field(payload, *names):
    for name in names:
        value = payload.get(name) if isinstance(payload, dict) else None
        if value:
            return str(value)
    return ""


def extract(payload, url: str, kind: str) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("JD API returned an unexpected payload")
    title = _field(payload, "title", "name", "text")
    body = _field(payload, "content", "descriptionHtml", "description_html", "descriptionPlain", "description", "details")
    if not body and isinstance(payload.get("sections"), list):
        body = "\n".join(
            str(section.get("description", "")) for section in payload["sections"]
            if isinstance(section, dict)
        )
    text = clean_html(body) if "<" in body else body
    if "&lt;" in text or "&amp;" in text:
        decoded = html.unescape(text)
        text = clean_html(decoded) if "<" in decoded else decoded
    return {"ok": True, "url": url, "board_type": kind, "title": title, "text": text,
            "chars": len(text), **screen(text)}


def screen(text: str) -> dict:
    """Visa/eligibility screen for a fetched JD (explicit restrictions only)."""
    if jd_gates is None:
        return {"restricted": False, "visa_sponsorship": "Not sure"}
    result = jd_gates.posting_screen(text)
    return {"restricted": not result["pass"], "restriction": result["reason"],
            "visa_sponsorship": result["visa_sponsorship"]}


def fetch(url: str, kind: str | None = None) -> dict:
    if isinstance(kind, dict):
        kind = str(kind.get("type") or "") or None
    kind = kind or board_type(url)
    api = api_url(url, kind)
    try:
        if api:
            return extract(get_json(api), url, kind)
        markup = get(url)
        text = clean_html(markup)
        if not text:
            raise ValueError("no readable JD text on the page")
        return {"ok": True, "url": url, "board_type": kind, "title": "", "text": text,
                "chars": len(text), **screen(text)}
    except Exception as error:  # narrow CLI: report and let the caller decide
        return {"ok": False, "url": url, "board_type": kind, "error": str(error)}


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
