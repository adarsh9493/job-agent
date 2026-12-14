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
REDACTED = "[REDACTED]"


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
            if _SECRET_KEY_RE.search(str(key)):
                redacted[key] = REDACTED
            else:
                redacted[key] = redact_secrets(value)
        return redacted
    if isinstance(payload, list):
        return [redact_secrets(item) for item in payload]
    if isinstance(payload, str):
        return re.sub(
            r"(?i)\b(password|passwd|secret|token|api[_-]?key)\s*([=:])\s*(\S+)",
            lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}",
            payload,
        )
    return payload
