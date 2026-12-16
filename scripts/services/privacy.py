"""Sensitive-question classification and secret-redaction helpers."""
from __future__ import annotations

import re

# Questions matching these patterns must never be answered automatically. They are stored as
# `restricted` and require explicit per-use confirmation from the user.
SENSITIVE_QUESTION_PATTERNS = (
    r"\bimmigration\b",
    r"\bvisa\b",
    r"\bh[\s-]?1[\s-]?b\b",
    r"\bsponsor(?:ship|ed|ing|s)?\b",
    r"\bwork\s+authori[sz]ation\b",
    r"\bauthori[sz]ed\s+to\s+work\b",
    r"\bright\s+to\s+work\b",
    r"\beligib(?:le|ility)\s+to\s+work\b",
    r"\bemployment\s+eligibility\b",
    r"\bcitizen(?:ship)?\b",
    r"\bgreen\s+card\b",
    r"\bpermanent\s+residen(?:t|cy)\b",
    r"\bsecurity\s+clearance\b",
    r"\bclearance\b",
    r"\bbackground\s+check\b",
    r"\bcriminal\b",
    r"\bfelony\b",
    r"\bmisdemeanor\b",
    r"\blegal\s+declaration\b",
    r"\bdeclaration\b",
    r"\battestation\b",
    r"\bconsent\b",
    r"\blegal\b",
    r"\bssn\b",
    r"\bsocial\s+security\b",
    r"\btax\s+id\b",
    r"\bgovernment\s+id\b",
    r"\bpassport\b",
    r"\bdate\s+of\s+birth\b",
    r"\bgender\b",
    r"\brace\b",
    r"\bethnicity\b",
    r"\bveteran\b",
    r"\bdisability\b",
    r"\beeo\b",
    r"\bequal\s+employment\b",
    r"\bsalary\s+(?:expectation|requirement|range|floor|history)s?\b",
    r"\b(?:desired|expected|current)\s+salary\b",
    r"\bcompensation\s+(?:expectation|requirement|range)\b",
    r"\bwork\s+visa\b",
    r"\bi\s+certify\b",
    r"\bcertify\b",
)
_SENSITIVE_RE = re.compile("|".join(SENSITIVE_QUESTION_PATTERNS), re.IGNORECASE)

# Profile fields that must never be stored (AGENTS.md rule 5 and onboarding safety rules).
FORBIDDEN_KEY_PATTERNS = (
    r"^ssn$",
    r"social[\s_]?security",
    r"passport[\s_]?number",
    r"government[\s_]?id",
    r"driver[\s_]?licen[cs]e",
    r"bank[\s_]?account",
    r"routing[\s_]?number",
    r"credit[\s_]?card",
    r"card[\s_]?number",
    r"^cvv$",
    r"^pin$",
    r"tax[\s_]?id",
)
_FORBIDDEN_KEY_RE = re.compile("|".join(FORBIDDEN_KEY_PATTERNS), re.IGNORECASE)

_SECRET_KEY_RE = re.compile(
    r"password|passwd|secret|token|credential|api[\s_-]?key|apikey|authorization|cookie|session",
    re.IGNORECASE,
)
_NON_SECRET_DOMAIN_KEYS = {"work_authorization"}
REDACTED = "[REDACTED]"


def _is_secret_key(key) -> bool:
    text = str(key)
    normalized = re.sub(r"[\s_-]+", "_", text.strip().lower())
    if normalized in _NON_SECRET_DOMAIN_KEYS:
        return False
    return bool(_SECRET_KEY_RE.search(text))


_WINDOWS_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]:[\\/](?:[^\r\n\"'<>|:*?\\/]+[\\/])*[^\r\n\"'<>|:*?\\/\s]+"
)
_POSIX_PATH_RE = re.compile(
    r"(?<![\w:/])/(?:Users|home|var|tmp|etc|opt|mnt|private|root|srv|usr|Volumes|"
    r"workspace|data)(?:/[^\r\n\"'<>|/]+)*/[^\r\n\"'<>|\s/]+"
)
_SENSITIVE_QUERY_RE = re.compile(
    r"(?i)([?&](?:access_token|refresh_token|id_token|access[_-]?key|secret[_-]?key|"
    r"api[_-]?key|apikey|key|authorization|auth[_-]?token|sessionid|session|password|"
    r"passwd|pwd|secret|client[_-]?secret|token|sig|signature|auth)=)[^&#\s\"']+"
)
_CREDENTIAL_URL_RE = re.compile(r"(?i)(https?://)[^/\s:@\"']+:[^/\s@\"']+@")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_AUTH_HEADER_RE = re.compile(
    r"(?i)(\bauthorization\b)(\s*[:=]\s*)"
    r"(?:(?:bearer|token|basic|digest|negotiate|oauth|apikey|api[_-]?key|ssws|ntlm|hmac)\s+)?"
    r"(\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s&;,]+)"
)
_CREDENTIAL_ASSIGNMENT_RE = re.compile(
    r"(?i)(\b(?:password|passwd|secret|token|api[_-]?key|apikey|access[_-]?token|"
    r"refresh[_-]?token|auth[_-]?token|client[_-]?secret)\b)"
    r"(\s*[:=]\s*)"
    r"(\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s&;,]+)"
)
_PLAIN_KEY_ASSIGNMENT_RE = re.compile(
    r"(?i)(\bkey\b)(\s*=\s*)(\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s&;,]+)"
)


def _redact_assignment(match) -> str:
    return f"{match.group(1)}{match.group(2)}{REDACTED}"


def _redact_assignment_strings(text: str) -> str:
    text = _AUTH_HEADER_RE.sub(_redact_assignment, text)
    text = _CREDENTIAL_ASSIGNMENT_RE.sub(_redact_assignment, text)
    return _PLAIN_KEY_ASSIGNMENT_RE.sub(_redact_assignment, text)


def redact_text(value, *, root=None) -> str:
    """Redact local paths, credentials, and sensitive query values from diagnostic text."""
    text = str(value or "")
    if root is not None:
        candidates = [str(root)]
        try:
            from pathlib import Path
            candidates.append(str(Path(root).resolve()))
        except OSError:
            pass
        for candidate in sorted({item for item in candidates if item}, key=len, reverse=True):
            text = text.replace(candidate, "[profile]")
            text = text.replace(candidate.replace("\\", "/"), "[profile]")
    text = _CREDENTIAL_URL_RE.sub(lambda match: f"{match.group(1)}{REDACTED}@", text)
    text = _BEARER_RE.sub(f"Bearer {REDACTED}", text)
    text = _SENSITIVE_QUERY_RE.sub(lambda match: f"{match.group(1)}{REDACTED}", text)
    text = _redact_assignment_strings(text)
    text = _WINDOWS_PATH_RE.sub("[local path]", text)
    return _POSIX_PATH_RE.sub("[local path]", text)


def redact_sensitive(payload, *, root=None):
    """Recursively redact diagnostic strings and values keyed like secrets."""
    if isinstance(payload, dict):
        redacted = {}
        for key, value in payload.items():
            if _is_secret_key(key):
                redacted[key] = REDACTED
            else:
                redacted[key] = redact_sensitive(value, root=root)
        return redacted
    if isinstance(payload, list):
        return [redact_sensitive(item, root=root) for item in payload]
    if isinstance(payload, str):
        return redact_text(payload, root=root)
    return payload


def is_sensitive_question(question: str) -> bool:
    """True when a form question touches legal/immigration/sensitive attestations."""
    return bool(question and _SENSITIVE_RE.search(str(question)))


def sensitive_reason(question: str) -> str:
    if not question:
        return ""
    match = _SENSITIVE_RE.search(str(question))
    return f"restricted: matches sensitive pattern '{match.group(0)}'" if match else ""


def is_forbidden_key(key: str) -> bool:
    return bool(key and _FORBIDDEN_KEY_RE.search(str(key)))


def find_forbidden_keys(payload, prefix: str = "") -> list[str]:
    """Return dotted key paths for forbidden personal identifiers; values are never returned."""
    found: list[str] = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            key_text = str(key)
            path = f"{prefix}.{key_text}" if prefix else key_text
            if is_forbidden_key(key_text):
                found.append(path)
                continue
            found.extend(find_forbidden_keys(value, path))
    elif isinstance(payload, list):
        for index, value in enumerate(payload):
            found.extend(find_forbidden_keys(value, f"{prefix}[{index}]"))
    return found


def redact_secrets(payload):
    """Recursively mask values under secret-looking keys for safe logging/telemetry."""
    if isinstance(payload, dict):
        redacted = {}
        for key, value in payload.items():
            if _is_secret_key(key):
                redacted[key] = REDACTED
            else:
                redacted[key] = redact_secrets(value)
        return redacted
    if isinstance(payload, list):
        return [redact_secrets(item) for item in payload]
    if isinstance(payload, str):
        text = _BEARER_RE.sub(f"Bearer {REDACTED}", payload)
        return _redact_assignment_strings(text)
    return payload
