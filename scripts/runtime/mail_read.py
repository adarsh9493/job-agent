#!/usr/bin/env python
"""Read a narrow slice of mail from the job mailbox (hard rule 2).

    python scripts/runtime/mail_read.py --domain ashbyhq.com --since 2026-11-09
    python scripts/runtime/mail_read.py --domain myworkday.com --since 2026-11-05 --uid 154384 --body

One portal sender domain plus a date window, read-only. Gmail answers the search server-side
(`X-GM-RAW`), so this stays fast even though the INBOX holds tens of thousands of messages. The
harness mail tool is still the primary reader; this exists because its candidate cap and header
sweep time out on a full INBOX.

Output is one line of JSON. Only summaries by default; `--body` prints one message's text.
"""
from __future__ import annotations

import argparse
import email
import html
import imaplib
import os
import re
import sys
from datetime import date, datetime, timedelta
from email.header import decode_header, make_header
from pathlib import Path

from _common import PROFILE_PATH, read_json

MAX_WINDOW_DAYS = 30
SECRET_PATHS = (
    Path.home() / ".config" / "opencode" / "secrets" / "email_pass.txt",
    Path.home() / ".config" / "opencode" / "secrets" / "mail_pass.txt",
)


def build_query(domain: str, since: str) -> dict:
    """Validate the one-domain + date-window policy and return the IMAP search expression."""
    domain = (domain or "").strip().lower().lstrip("@")
    if not domain or " " in domain or "." not in domain:
        raise ValueError("one sender domain is required, e.g. ashbyhq.com")
    try:
        start = date.fromisoformat(str(since)[:10])
    except ValueError as exc:
        raise ValueError(f"invalid since date: {since!r}") from exc
    if start > date.today():
        raise ValueError("since date is in the future")
    if (date.today() - start).days > MAX_WINDOW_DAYS:
        raise ValueError(f"window too wide: {MAX_WINDOW_DAYS} days max, narrow --since")
    return {
        "raw": f"from:(@{domain}) after:{start.isoformat().replace('-', '/')}",
        "imap": f'(SINCE "{start.strftime("%d-%b-%Y")}" FROM "@{domain}")',
        "domain": domain,
        "since": start.isoformat(),
    }


def credentials() -> tuple[str, str]:
    user = (os.environ.get("EMAIL_USER") or os.environ.get("EMAIL_ADDRESS")
            or (read_json(PROFILE_PATH, {}) or {}).get("identity", {}).get("email"))
    if not user:
        raise ValueError("no mailbox user: set EMAIL_USER or fill profile.json identity.email")
    password = os.environ.get("EMAIL_PASS")
    if not password:
        for candidate in SECRET_PATHS:
            if candidate.exists():
                password = candidate.read_text(encoding="utf-8").strip()
                break
    if not password:
        raise ValueError("no mailbox password: set EMAIL_PASS or store it in secrets/mail_pass.txt")
    return user.strip(), password


def _decode(raw) -> str:
    try:
        text = str(make_header(decode_header(raw or "")))
    except (UnicodeDecodeError, LookupError):
        text = str(raw or "")
    return re.sub(r"\s+", " ", text).strip()


def _connect(user: str, password: str):
    server = imaplib.IMAP4_SSL(os.environ.get("IMAP_HOST", "imap.gmail.com"), 993)
    server.login(user, password)
    server.select("INBOX", readonly=True)
    return server


def _uids(server, query: dict) -> list[bytes]:
    try:
        status, data = server.uid("SEARCH", None, "X-GM-RAW", f'"{query["raw"]}"')
    except imaplib.IMAP4.error:
        status, data = server.uid("SEARCH", None, query["imap"])
    if status != "OK" or not data or not data[0]:
        return []
    return data[0].split()


def search(domain: str, since: str, limit: int = 20, user=None, password=None) -> dict:
    query = build_query(domain, since)
    user, password = user or credentials()[0], password or credentials()[1]
    server = _connect(user, password)
    try:
        uids = _uids(server, query)
        hits = []
        for uid in uids[-limit:]:
            status, data = server.uid(
                "FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
            if status != "OK" or not data or not data[0]:
                continue
            header = email.message_from_bytes(data[0][1])
            hits.append({
                "uid": uid.decode(),
                "date": _decode(header.get("Date")),
                "from": _decode(header.get("From")),
                "subject": _decode(header.get("Subject")),
            })
        return {"query": query["raw"], "hits": len(uids), "messages": hits,
                "scope": "OTPs, verification links, confirmations, rejections only"}
    finally:
        try:
            server.logout()
        except imaplib.IMAP4.error:
            pass


def _parts_text(message) -> str:
    chunks = []
    for part in (message.walk() if message.is_multipart() else [message]):
        kind = part.get_content_type()
        if kind not in ("text/plain", "text/html"):
            continue
        try:
            text = part.get_payload(decode=True).decode(
                part.get_content_charset() or "utf-8", "replace")
        except (LookupError, ValueError):
            continue
        if kind == "text/html":
            text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
            text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", text))
        chunks.append(text)
    text = re.sub(r"[ \t]+", " ", "\n".join(chunks).replace("\r\n", "\n").replace("\r", "\n"))
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def read_body(domain: str, since: str, uid: str, chars: int = 4000) -> dict:
    build_query(domain, since)
    user, password = credentials()
    server = _connect(user, password)
    try:
        status, data = server.uid("FETCH", uid, "(BODY.PEEK[])")
        if status != "OK" or not data or not data[0]:
            raise ValueError(f"message {uid} not found in INBOX")
        message = email.message_from_bytes(data[0][1])
        body = _parts_text(message)
        return {"uid": uid, "date": _decode(message.get("Date")),
                "from": _decode(message.get("From")),
                "subject": _decode(message.get("Subject")),
                "body": body[:chars], "truncated": len(body) > chars}
    finally:
        try:
            server.logout()
        except imaplib.IMAP4.error:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--domain", required=True, help="one portal sender domain")
    parser.add_argument("--since", default=(date.today() - timedelta(days=7)).isoformat())
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--uid", help="read one message body (from a previous search)")
    parser.add_argument("--chars", type=int, default=4000)
    args = parser.parse_args(argv)

    try:
        if args.uid:
            result = read_body(args.domain, args.since, args.uid, args.chars)
        else:
            result = search(args.domain, args.since, args.limit)
    except (ValueError, OSError, imaplib.IMAP4.error) as error:
        print(f"mail read failed: {error}", file=sys.stderr)
        return 2
    from _common import emit
    emit(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
