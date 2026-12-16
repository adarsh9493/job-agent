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


_WINDOWS_PATH_START_RE = re.compile(r"(?<![A-Za-z0-9/])[A-Za-z]:[\\/]")
_WINDOWS_DRIVE_PATH_RE = re.compile(r"[A-Za-z]:[\\/]")
_POSIX_PATH_ROOTS = (
    "Users", "home", "var", "tmp", "etc", "opt", "mnt", "private", "root", "srv",
    "usr", "Volumes", "workspace", "data",
)
_POSIX_PATH_START_RE = re.compile(
    r"(?<![\w/])/(?:" + "|".join(sorted(_POSIX_PATH_ROOTS, key=len, reverse=True)) +
    r")(?![A-Za-z0-9_.-])"
)
_FILE_URL_PREFIX_RE = re.compile(r"(?i)\bfile:(?://(?:localhost)?)?")
_FILE_URL_POSIX_PATH_RE = re.compile(
    r"/(?:" + "|".join(sorted(_POSIX_PATH_ROOTS, key=len, reverse=True)) +
    r")(?![A-Za-z0-9_.-])"
)
# Characters that delimit a path in diagnostic prose. Path candidates never consume
# query strings or surrounding punctuation; those are preserved for other redactors.
_PATH_DELIMITERS = frozenset("\"'<>|,;:()[]{}?#&=")
_PATH_WORD_MARKS = frozenset("._-~@#%+")
_PATH_TRIM_PUNCT = ".,;:!?"
_DIAGNOSTIC_BOUNDARY_WORDS = frozenset({
    "permission", "denied", "fail", "failed", "failing", "failure", "error", "errors",
    "warning", "warnings", "cannot", "cant", "can't", "could", "couldn't", "unable",
    "not", "no", "such", "found", "missing", "invalid", "forbidden", "unavailable",
    "unreachable", "timeout", "timed", "out", "code", "errno", "while", "when",
    "during", "after", "before", "opening", "reading", "writing", "copying",
    "copied", "successfully", "success", "complete", "completed", "trailing", "next",
    "step", "more", "returned", "rejected", "exists", "already", "unexpected",
    "because", "but", "and", "or", "to", "from", "at", "in", "on", "by", "with",
    "without", "for", "is", "are", "was", "were", "has", "had", "have", "does",
    "did", "do", "see", "check", "please", "try", "again", "details", "detail",
    "info", "debug", "unreadable", "readable", "locked", "busy",
})
_SENSITIVE_QUERY_RE = re.compile(
    r"(?i)([?&](?:access_token|refresh_token|id_token|access[_-]?key|secret[_-]?key|"
    r"api[_-]?key|apikey|key|authorization|auth[_-]?token|sessionid|session|password|"
    r"passwd|pwd|secret|client[_-]?secret|token|sig|signature|auth)=)[^&#\s\"']+"
)
_CREDENTIAL_URL_RE = re.compile(r"(?i)(https?://)[^/\s:@\"']+:[^/\s@\"']+@")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_ASSIGNMENT_START_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])"
    r"(password|passwd|secret|token|api[_-]?key|apikey|access[_-]?token|"
    r"refresh[_-]?token|auth[_-]?token|client[_-]?secret|secret[_-]?key|"
    r"authorization|key)"
    r"(?![A-Za-z0-9_])([ \t]*[:=][ \t]*)"
)
_AUTH_SCHEMES = frozenset({
    "bearer", "token", "basic", "digest", "negotiate", "oauth", "apikey", "api-key",
    "api_key", "ssws", "ntlm", "hmac", "custom", "aws4-hmac-sha256",
})
_CREDENTIAL_VALUE_STOP = frozenset("&;,()<>|#")
_TRAILING_VALUE_PUNCT = frozenset(".,;:!?")


def _is_path_word(token: str) -> bool:
    if not token:
        return False
    if token[0].isupper() or any(char.isdigit() for char in token):
        return True
    return any(char in _PATH_WORD_MARKS for char in token)


def _is_diagnostic_boundary(token: str) -> bool:
    cleaned = token.strip("\"'()[]{}.,;:!?").lower()
    return bool(cleaned) and cleaned in _DIAGNOSTIC_BOUNDARY_WORDS


def _scan_path_component(text: str, start: int, separators: frozenset[str]) -> int:
    """Return the end index of one path component starting at ``start``.

    Components followed by a path separator may contain arbitrary spaces, including
    lowercase, mixed-case, uppercase, and repeated spaces (for example
    ``Program Files/``, ``My Documents/``, or ``my documents/``). For a final component
    or directory without a trailing separator, space-separated tokens are included
    until a recognized diagnostic boundary word, a filename token (containing a dot)
    followed by more prose, or surrounding punctuation. A separator immediately after
    accepted path tokens (including after a trailing space) continues the path; if a
    diagnostic boundary was hit first, the path stops and prose is preserved.

    This intentionally uses a conservative diagnostic-word boundary list for
    ambiguous final directory names; the first component token is always included and
    trailing sentence punctuation is left outside the path.
    """
    length = len(text)
    segment_end = start
    while segment_end < length:
        char = text[segment_end]
        if char in separators or char in "\r\n" or char in _PATH_DELIMITERS:
            break
        segment_end += 1
    raw = text[start:segment_end]
    tokens = list(re.finditer(r"\S+", raw))
    if not tokens:
        return start
    end = start + tokens[0].end()
    file_like = "." in tokens[0].group(0)
    accepted_all = True
    for match in tokens[1:]:
        token = match.group(0)
        if file_like or _is_diagnostic_boundary(token):
            accepted_all = False
            break
        end = start + match.end()
        if "." in token:
            file_like = True
    if (accepted_all and segment_end < length and text[segment_end] in separators
            and not text[start + tokens[-1].end():segment_end].strip()):
        # Separator immediately follows the component (allowing trailing whitespace
        # before an otherwise path-like continuation).
        return segment_end
    while end > start and text[end - 1] in _PATH_TRIM_PUNCT:
        end -= 1
    return end


def _scan_path_end(text: str, root_end: int, separators: frozenset[str]) -> int:
    length = len(text)
    index = root_end
    while index < length:
        char = text[index]
        if char in separators:
            remaining = index + 1
            if remaining >= length or text[remaining].isspace() \
                    or text[remaining] in _PATH_DELIMITERS:
                # Preserve a trailing separator as part of the directory path.
                return remaining
            component_end = _scan_path_component(text, remaining, separators)
            if component_end <= remaining:
                return remaining
            index = component_end
            if index < length and text[index] not in separators:
                return index
            continue
        if char.isspace() or char in _PATH_DELIMITERS:
            return index
        component_end = _scan_path_component(text, index, separators)
        if component_end <= index:
            return index
        index = component_end
        if index < length and text[index] not in separators:
            return index
    return index


def _inside_remote_url(text: str, start: int) -> bool:
    """True when ``start`` lies inside a non-whitespace URL token with ``://``."""
    token_start = start
    while token_start > 0 and not text[token_start - 1].isspace() \
            and text[token_start - 1] not in "\"'<>()[]{};,":
        token_start -= 1
    return "://" in text[token_start:start]


def _redact_path_pattern(text: str, start_re, separators: frozenset[str]) -> str:
    pieces = []
    position = 0
    for match in start_re.finditer(text):
        start = match.start()
        if start < position or _inside_remote_url(text, start):
            continue
        end = _scan_path_end(text, match.end(), separators)
        if end <= start:
            continue
        pieces.append(text[position:start])
        pieces.append("[local path]")
        position = end
    if not pieces:
        return text
    pieces.append(text[position:])
    return "".join(pieces)


def _redact_file_urls(text: str) -> str:
    """Redact local filesystem paths embedded in ``file:`` URLs.

    Only local paths rooted at recognized POSIX roots or a Windows drive path are
    matched; ordinary HTTPS URLs are left untouched. The safe URL prefix
    ``file:///`` is retained before the path marker.
    """
    pieces = []
    position = 0
    for match in _FILE_URL_PREFIX_RE.finditer(text):
        start = match.start()
        if start < position:
            continue
        path_start = match.end()
        remainder = text[path_start:]
        if remainder.startswith("/") and len(remainder) > 1 \
                and re.match(r"[A-Za-z]:[\\/]", remainder[1:]):
            path_start += 1
        path_start_for_match = path_start
        windows_match = _WINDOWS_DRIVE_PATH_RE.match(text, path_start_for_match)
        if windows_match is not None:
            path_end = _scan_path_end(
                text, windows_match.end(), frozenset("\\/")
            )
        else:
            posix_match = _FILE_URL_POSIX_PATH_RE.match(text, path_start_for_match)
            if posix_match is None:
                continue
            path_end = _scan_path_end(text, posix_match.end(), frozenset("/"))
        if path_end <= path_start_for_match:
            continue
        pieces.append(text[position:start])
        pieces.append("file:///[local path]")
        position = path_end
    if not pieces:
        return text
    pieces.append(text[position:])
    return "".join(pieces)


def _line_end(text: str, start: int) -> int:
    length = len(text)
    index = start
    while index < length and text[index] not in "\r\n":
        index += 1
    return index


def _quoted_value_end(text: str, start: int) -> int | None:
    quote = text[start]
    length = len(text)
    index = start + 1
    escaped = False
    while index < length:
        char = text[index]
        if char in "\r\n":
            return None
        if escaped:
            escaped = False
            index += 1
            continue
        if char == "\\":
            escaped = True
            index += 1
            continue
        if char == quote:
            return index + 1
        index += 1
    return None


def _unquoted_value_end(text: str, start: int) -> int:
    length = len(text)
    index = start
    while index < length:
        char = text[index]
        if char in "\r\n" or char.isspace() or char in _CREDENTIAL_VALUE_STOP \
                or char in "\"'":
            break
        index += 1
    end = index
    while end > start and text[end - 1] in _TRAILING_VALUE_PUNCT:
        # Leave sentence/diagnostic punctuation outside an unquoted credential value.
        end -= 1
    return end


_AUTH_PARAM_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")


def _auth_param_equals_pos(text: str, start: int) -> int | None:
    match = _AUTH_PARAM_NAME_RE.match(text, start)
    if match is None:
        return None
    index = match.end()
    length = len(text)
    while index < length and text[index] in " \t":
        index += 1
    if index < length and text[index] == "=":
        return index + 1
    return None


def _scan_authorization_params(text: str, start: int) -> int | None:
    """Scan comma/whitespace-separated ``name=value`` auth header parameters.

    Returns the end index of the last parameter value. Quoted values (including
    escaped quotes) are consumed completely; an unterminated quoted value is
    redacted conservatively to the end of the line.
    """
    length = len(text)
    cursor = start
    last_end = start
    found = False
    while cursor < length:
        while cursor < length and text[cursor] in " \t":
            cursor += 1
        if cursor >= length or text[cursor] in "\r\n":
            break
        if text[cursor] == ",":
            cursor += 1
            while cursor < length and text[cursor] in " \t":
                cursor += 1
        value_start = _auth_param_equals_pos(text, cursor)
        if value_start is None:
            break
        found = True
        while value_start < length and text[value_start] in " \t":
            value_start += 1
        if value_start >= length or text[value_start] in "\r\n":
            last_end = value_start
            break
        if text[value_start] in "\"'":
            quoted_end = _quoted_value_end(text, value_start)
            if quoted_end is None:
                return _line_end(text, value_start)
            last_end = quoted_end
            cursor = quoted_end
        else:
            value_end = value_start
            while value_end < length and text[value_end] not in "\r\n" \
                    and not text[value_end].isspace() and text[value_end] not in ",;":
                value_end += 1
            last_end = value_end
            cursor = value_end
    return last_end if found else None


def _parse_credential_value(text: str, name: str, value_start: int) -> int | None:
    length = len(text)
    if value_start >= length or text[value_start] in "\r\n":
        return None
    if text[value_start] in "\"'":
        quoted_end = _quoted_value_end(text, value_start)
        if quoted_end is not None:
            return quoted_end
        # An unterminated quote has no reliable boundary; redact conservatively to
        # the end of the line rather than leaking credential fragments.
        return _line_end(text, value_start)
    if name == "authorization":
        first_end = value_start
        while first_end < length and text[first_end] not in "\r\n" \
                and not text[first_end].isspace() \
                and text[first_end] not in _CREDENTIAL_VALUE_STOP \
                and text[first_end] not in "\"'":
            first_end += 1
        first_token = text[value_start:first_end]
        spaced = first_end
        while spaced < length and text[spaced] in " \t":
            spaced += 1
        if (first_token and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", first_token)
                and spaced > first_end and spaced < length
                and text[spaced] not in "\r\n"):
            # Multi-parameter schemes such as Digest carry ``name="value"`` pairs;
            # redact the entire parameter list conservatively.
            params_end = _scan_authorization_params(text, spaced)
            if params_end is not None and params_end > spaced:
                return params_end
            # Authorization header with a single credential token after a scheme
            # such as ``Token``/``Basic``/``Custom``; preserve trailing prose.
            if first_token.lower() in _AUTH_SCHEMES:
                if text[spaced] in "\"'":
                    quoted_end = _quoted_value_end(text, spaced)
                    return quoted_end if quoted_end is not None \
                        else _line_end(text, value_start)
                next_end = _unquoted_value_end(text, spaced)
                if next_end > spaced:
                    return next_end
            # Unknown scheme words still consume the credential token following them
            # when it is present, but never swallow unrelated words after that token.
            if first_token.lower() not in _AUTH_SCHEMES and spaced < length:
                if text[spaced] in "\"'":
                    quoted_end = _quoted_value_end(text, spaced)
                    if quoted_end is not None:
                        return quoted_end
                    return _line_end(text, value_start)
                next_end = _unquoted_value_end(text, spaced)
                if next_end > spaced:
                    return next_end
        end = _unquoted_value_end(text, value_start)
        return end if end > value_start else None
    end = _unquoted_value_end(text, value_start)
    return end if end > value_start else None


def _redact_credential_strings(text: str) -> str:
    """Redact credential assignments with quote/punctuation-aware boundaries."""
    pieces = []
    position = 0
    search_from = 0
    while True:
        match = _ASSIGNMENT_START_RE.search(text, search_from)
        if match is None:
            break
        name = match.group(1).lower()
        separator = match.group(2)
        if name == "key" and separator.strip().startswith(":"):
            # Plain ``key=`` is treated as credential-like; avoid rewriting ordinary
            # colon-separated prose mentioning the word "key".
            search_from = match.end()
            continue
        value_start = match.end()
        value_end = _parse_credential_value(text, name, value_start)
        if value_end is None or value_end <= value_start:
            search_from = match.end()
            continue
        pieces.append(text[position:match.start()])
        pieces.append(text[match.start():value_start])
        pieces.append(REDACTED)
        position = value_end
        search_from = value_end
    if not pieces:
        return text
    pieces.append(text[position:])
    return "".join(pieces)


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
    text = _redact_credential_strings(text)
    text = _redact_file_urls(text)
    text = _redact_path_pattern(text, _WINDOWS_PATH_START_RE, frozenset("\\/"))
    return _redact_path_pattern(text, _POSIX_PATH_START_RE, frozenset("/"))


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
        text = _SENSITIVE_QUERY_RE.sub(lambda match: f"{match.group(1)}{REDACTED}", text)
        return _redact_credential_strings(text)
    return payload
