"""Sensitive-question classification and secret-redaction helpers.

Privacy architecture
--------------------
`redact_text` is the single string-output boundary used by CLI adapters, the UI API/server, and
services that persist or return diagnostic text. It applies, in order:

1. Explicit profile-root recognition (when the caller supplies ``root``), so profile paths are
   redacted even when they live under an otherwise unrecognized POSIX root.
2. Embedded URL credentials, bearer tokens, sensitive query parameters, and credential
   assignments.
3. Local and remote ``file://`` URLs (authority + path).
4. Non-HTTP URI schemes (``vscode://``, ``s3://``, ``ftp://``, ...), where embedded local paths
   are redacted while the scheme/authority are preserved.
5. Absolute path spans for POSIX, Windows drive, Windows root-relative (single leading
   backslash), UNC (backslash and forward-slash), and extended Windows (``\\\\?\\``) paths.
   Ordinary HTTP(S) URL path components are preserved; local filesystem paths inside HTTP(S)
   query strings/fragments are redacted.

`redact_sensitive` recursively applies `redact_text` to nested dictionaries/lists and masks
secret-looking keys; `redact_secrets` is the credential-focused helper retained for callers that
only need secret masking. Redaction is idempotent and preserves useful diagnostic prose where a
structural boundary exists. Unquoted paths with spaces are inherently ambiguous; the scanner
prefers consuming adjacent prose over guessing a boundary that could leak path fragments.
"""
from __future__ import annotations

import os
import re
from functools import lru_cache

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
LOCAL_PATH = "[local path]"
REMOTE_HOST = "[remote]"

# --------------------------------------------------------------------------------------
# Credential/query patterns
# --------------------------------------------------------------------------------------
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

# --------------------------------------------------------------------------------------
# Path/URI patterns
# --------------------------------------------------------------------------------------
_WINDOWS_PATH_START_RE = re.compile(r"(?<![A-Za-z0-9/])[A-Za-z]:[\\/]")
_EXTENDED_WINDOWS_PREFIX = "\\\\?\\"
_WINDOWS_EXTENDED_START_RE = re.compile(
    r"(?<![\w\\])" + re.escape(_EXTENDED_WINDOWS_PREFIX)
)
_UNC_BACKSLASH_START_RE = re.compile(r"(?<![\w\\])(?:\\\\)+[^\s\\/]")
_UNC_FORWARD_START_RE = re.compile(r"(?<![\w:/\\])//[^\s/\\]")
_WIN_ROOT_RELATIVE_START_RE = re.compile(r"(?<![\w\\/])\\(?=[A-Za-z0-9._~-])")
_POSIX_PATH_START_RE = re.compile(r"(?<![\w/])/(?=[A-Za-z0-9._~-])")
_FILE_URL_PATH_RE = re.compile(r"(?i)\bfile:")
_FILE_URL_REDACTED_RE = re.compile(
    r"(?i)file://(?:\[remote\](?:/\[local path\])?|/\[local path\])"
)
_HTTP_URL_RE = re.compile(r"(?i)\bhttps?://[^\s\"'<>]+")
_URI_SCHEME_RE = re.compile(r"(?i)([A-Za-z][A-Za-z0-9+.-]*):\/\/")
_QUERY_KEY_RE = re.compile(r"^\?[A-Za-z_][A-Za-z0-9_.-]*=")
_QUERY_AMP_RE = re.compile(r"^&[A-Za-z_][A-Za-z0-9_.-]*=")
_DRIVE_AFTER_SLASH_RE = re.compile(r"[\\/][A-Za-z]:[\\/]")

_PATH_SEPARATORS = frozenset("\\/")
_PATH_TRAILING_PUNCT = frozenset(".!?")
_PATH_CLOSERS = frozenset(")]}")
_PATH_TRIM_PUNCT = ".,;:!?"

# Generic system/app roots that are commonly mentioned as prose directory references. A single
# component such as "/data" followed by lowercase prose is treated as prose rather than a private
# absolute path; any path with another separator (e.g. "/data/file") is still redacted.
_PROSE_DIRECTORY_ROOTS = frozenset({
    "data", "tmp", "var", "etc", "opt", "usr", "srv", "mnt", "workspace", "docs", "files",
    "app", "applications", "library",
})

# Browser/UI API route prefixes are relative URLs, not filesystem paths. Preserve them even
# though they start with '/'.
_RELATIVE_URL_PREFIXES = frozenset({"api", "ui", "static", "assets"})

# Roots that may appear as the first path component inside a non-HTTP URI path segment
# (for example vscode://file/<local-root>/secret.pdf or s3://bucket/<local-root>/file.txt).
_URI_LOCAL_ROOTS = frozenset({
    "users", "home", "app", "workspace", "data", "var", "tmp", "etc", "opt", "mnt",
    "private", "root", "srv", "usr", "volumes", "documents", "desktop", "downloads",
})


def _is_secret_key(key) -> bool:
    text = str(key)
    normalized = re.sub(r"[\s_-]+", "_", text.strip().lower())
    if normalized in _NON_SECRET_DOMAIN_KEYS:
        return False
    return bool(_SECRET_KEY_RE.search(text))


def _line_end(text: str, start: int) -> int:
    length = len(text)
    index = start
    while index < length and text[index] not in "\r\n":
        index += 1
    return index


def _quote_for_path_start(text: str, start: int) -> str | None:
    """Return the quote immediately enclosing ``start``, if any."""
    if start > 0 and text[start - 1] in "\"'":
        return text[start - 1]
    return None


def _trim_path_punctuation(text: str, index: int) -> int:
    while index > 0 and text[index - 1] in _PATH_TRIM_PUNCT:
        index -= 1
    return index


def _is_file_like_component(component: str) -> bool:
    """True for a likely filename token such as ``board.txt`` or ``resume_v2.pdf``.

    A dot alone is not enough: abbreviation/version tokens such as ``Dr.`` or ``v1.2`` must not
    terminate a directory path. Require a non-empty suffix after the final dot that includes an
    alphabetic character.
    """
    token = str(component or "").strip().strip("\"'`")
    if not token or token in (".", "..") or "." not in token:
        return False
    suffix = token.rsplit(".", 1)[-1]
    return bool(suffix) and any(char.isalpha() for char in suffix)


def _last_component_token(text: str, component_start: int, index: int) -> str:
    chunk = text[component_start:index]
    parts = chunk.rsplit(None, 1)
    return parts[-1] if parts else chunk


def _next_token(text: str, start: int) -> tuple[str, int]:
    length = len(text)
    index = start
    while index < length and text[index] in " \t":
        index += 1
    if index >= length or text[index] in "\r\n":
        return "", index
    end = index
    while end < length and not text[end].isspace():
        end += 1
    return text[index:end], index


def _token_continues_path(token: str) -> bool:
    if not token:
        return False
    if any(sep in token for sep in ("/", "\\")):
        return True
    return _is_file_like_component(token.strip("\"',;:)]}"))


def _valid_posix_start(text: str, start: int) -> bool:
    """Reject prose directory references such as ``see /data directory``."""
    if start > 0 and text[start - 1] in "\"'":
        return True
    length = len(text)
    index = start + 1
    while index < length and text[index] not in " \t\r\n\"'<>()[]{};,":
        index += 1
    head = text[start + 1:index]
    first_segment = head.split("/", 1)[0].lower()
    if first_segment in _RELATIVE_URL_PREFIXES:
        return False
    if "/" in head:
        return True
    token = text[start:index].rstrip(".,;:!?)]}")
    if _is_file_like_component(token):
        return True
    # A single bare directory token followed by lowercase prose is a directory reference.
    if token.startswith("/") and token[1:].lower() in _PROSE_DIRECTORY_ROOTS:
        if index < length and text[index] in " \t":
            next_token, _ = _next_token(text, index)
            next_word = next_token.lstrip("([\"'").strip(".,;:!?)]}")
            if next_word and next_word[0].islower():
                return False
    return True


def _valid_win_relative_start(text: str, start: int) -> bool:
    """Only treat a lone leading backslash as a path when another separator follows."""
    length = len(text)
    index = start + 1
    while index < length and text[index] not in " \t\r\n":
        if text[index] in "\\/":
            return True
        index += 1
    return False


def _root_candidates(root) -> list[str]:
    if root is None:
        return []
    try:
        raw = str(root).strip()
    except Exception:  # noqa: BLE001 - defensive for odd root objects
        return []
    if not raw:
        return []
    candidates = {
        raw,
        raw.replace("\\", "/"),
        raw.replace("/", "\\"),
    }
    try:
        from pathlib import Path

        resolved = str(Path(root).resolve())
        candidates.update({resolved, resolved.replace("\\", "/"), resolved.replace("/", "\\")})
    except (OSError, ValueError):
        pass
    cleaned = []
    for item in candidates:
        item = item.strip().rstrip("\\/")
        if len(item) <= 1 or re.fullmatch(r"[A-Za-z]:", item):
            continue
        cleaned.append(item)
    # Longest first so a broader root never shadows a more specific variant.
    return sorted(set(cleaned), key=len, reverse=True)


@lru_cache(maxsize=128)
def _compile_root_pattern_resolved(root_key: str, raw_relative: str = ""):
    candidates = set(_root_candidates(root_key))
    if raw_relative:
        relative = raw_relative.strip().rstrip("\\/")
        if relative and len(relative) > 1 and not re.fullmatch(r"[A-Za-z]:", relative):
            candidates.update({
                relative,
                relative.replace("\\", "/"),
                relative.replace("/", "\\"),
            })
    if not candidates:
        return None
    ordered = sorted(candidates, key=len, reverse=True)
    pattern = r"(?<![\w])(?:" + "|".join(re.escape(item) for item in ordered) + \
              r")(?![A-Za-z0-9_.-])"
    return re.compile(pattern, re.IGNORECASE)


@lru_cache(maxsize=256)
def _resolve_root_cache_key(raw: str, cwd: str) -> str:
    try:
        from pathlib import Path

        path = Path(raw).expanduser()
        if not path.is_absolute() and cwd:
            path = Path(cwd) / path
        return str(path.resolve())
    except (OSError, ValueError):
        return raw


def _root_cache_key(root) -> str:
    """Cache equivalent roots under their resolved absolute path, not relative input text."""
    if root is None:
        return ""
    raw = str(root).strip()
    if not raw:
        return ""
    return _resolve_root_cache_key(raw, os.getcwd())


def _compile_root_pattern(root):
    raw = str(root).strip() if root is not None else ""
    if not raw:
        return None
    raw_relative = ""
    try:
        from pathlib import Path

        if not Path(raw).expanduser().is_absolute():
            raw_relative = raw
    except (OSError, ValueError):
        raw_relative = raw if not str(root).startswith(("/", "\\")) and not re.match(
            r"^[A-Za-z]:", raw
        ) else ""
    return _compile_root_pattern_resolved(_root_cache_key(root), raw_relative)


def _path_start_specs(root=None):
    specs = []
    root_pattern = _compile_root_pattern(root)
    if root_pattern is not None:
        specs.append(("root", root_pattern))
    specs.extend((
        ("extended", _WINDOWS_EXTENDED_START_RE),
        ("unc", _UNC_BACKSLASH_START_RE),
        ("unc_fwd", _UNC_FORWARD_START_RE),
        ("win_drive", _WINDOWS_PATH_START_RE),
        ("win_rel", _WIN_ROOT_RELATIVE_START_RE),
        ("posix", _POSIX_PATH_START_RE),
    ))
    return specs


def _find_next_path_start(text: str, position: int, specs):
    best_start = None
    best_priority = None
    best_kind = None
    for priority, (kind, regex) in enumerate(specs):
        match = regex.search(text, position)
        while match is not None:
            start = match.start()
            if kind == "posix":
                valid = _valid_posix_start(text, start)
            elif kind == "win_rel":
                valid = _valid_win_relative_start(text, start)
            else:
                valid = True
            if valid:
                break
            match = regex.search(text, start + 1)
        if match is None:
            continue
        start = match.start()
        if (best_start is None or start < best_start
                or (start == best_start and priority < best_priority)):
            best_start = start
            best_priority = priority
            best_kind = kind
    return best_start, best_kind


def _path_starts_at(text: str, index: int, specs) -> bool:
    start, kind = _find_next_path_start(text, index, specs)
    if start != index:
        return False
    if kind == "posix":
        # A space followed by "/file.txt" directly after a directory-like path is treated as
        # the same path with a spacing artifact, not a separate single-component root file.
        end = index + 1
        while end < len(text) and text[end] not in " \t\r\n\"'<>()[]{};,":
            end += 1
        token = text[index:end].rstrip(".,;:!?)]}")
        if "/" not in token[1:] and _is_file_like_component(token):
            return False
    return True


def _query_follows(text: str, index: int, component_start: int | None = None) -> bool:
    """True when ``?`` starts a real URL-style query suffix, not a literal path component.

    A literal ``?`` in a POSIX/Windows/file name can be followed by text that looks like
    ``name=value``. Treat the suffix as a query only when every parameter value is free of
    unescaped path separators and either there are multiple ``&name=`` parameters or the token
    before ``?`` is file-like (which preserves the existing diagnostic query convention).
    """
    match = _QUERY_KEY_RE.match(text[index:index + 96])
    if match is None:
        return False
    cursor = index + match.end()
    values = []
    while True:
        start = cursor
        while cursor < len(text):
            char = text[cursor]
            if char in "/\\":
                return False
            if char in "\r\n\"'<>":
                break
            if char.isspace():
                next_token, _ = _next_token(text, cursor)
                if next_token and _token_continues_path(next_token):
                    return False
                break
            if char == "&":
                if _QUERY_AMP_RE.match(text[cursor:cursor + 128]):
                    break
                cursor += 1
                continue
            if char == "#":
                fragment_tail = text[cursor + 1:cursor + 129]
                if "/" in fragment_tail.split(None, 1)[0] or \
                        "\\" in fragment_tail.split(None, 1)[0]:
                    return False
                break
            cursor += 1
        values.append(text[start:cursor])
        if cursor < len(text) and text[cursor] == "&":
            amp_match = _QUERY_AMP_RE.match(text[cursor:cursor + 128])
            if amp_match is not None:
                cursor += amp_match.end()
                continue
        break
    if len(values) > 1:
        return True
    if component_start is not None:
        before = _last_component_token(text, component_start, index)
        before = before.strip("\"',;:)]}")
        if _is_file_like_component(before):
            return True
    return False


def _hash_is_fragment(text: str, index: int, component_start: int) -> bool:
    if index <= 0 or text[index - 1].isspace():
        return False
    tail = text[index + 1:index + 129]
    suffix_chars = []
    for char in tail:
        if char in "/\\":
            # A separator after '#' belongs to a directory/file name such as
            # "report.pdf#v2/secret.pdf", not a URL fragment.
            return False
        if char in "\r\n\"'<>" or char.isspace():
            break
        suffix_chars.append(char)
    suffix = "".join(suffix_chars)
    # Version-like directory/file suffixes (e.g. "report.pdf#v2") are literal path text.
    if re.match(r"^(?:v?\d+(?:[._-]\d+)*)$", suffix, re.IGNORECASE):
        return False
    last_token = _last_component_token(text, component_start, index)
    return _is_file_like_component(last_token.strip("\"',;:)]}"))


def _amp_is_query_boundary(text: str, index: int) -> bool:
    return bool(_QUERY_AMP_RE.match(text[index:index + 128]))


def _punctuation_continues_path(text: str, start: int, component_start: int,
                                index: int, run_end: int, separators) -> bool:
    if run_end >= len(text) or text[run_end] in "\r\n":
        return False
    if not text[run_end].isspace():
        return True
    next_token, _ = _next_token(text, run_end)
    if not next_token:
        return False
    if _token_continues_path(next_token):
        return True
    # Abbreviation-style tokens such as "Dr." in an unquoted path: do not stop and leak the
    # following name as prose.
    run = text[index:run_end]
    if run == ".":
        before = _last_component_token(text, component_start, index)
        before = before.lstrip("\"'")
        if before and len(before) <= 3 and before.isalpha():
            return True
    return False


def _scan_path_span(text: str, start: int, separators: frozenset[str], *,
                    context: str = "path", specs=None) -> int:
    """Return the end index of a path starting at ``start``.

    Structural boundaries are preferred: matching quote, line break, sentence/structural
    punctuation followed by whitespace, closing bracket followed by whitespace/punctuation, a
    query/fragment delimiter, whitespace followed by another recognized absolute path, or a
    trailing separator. In query context, ``&name=`` also starts the next query parameter.

    Unquoted whitespace remains ambiguous. A filename-like final token (``board.txt``) stops
    before following prose; dotted directory tokens that are followed by further path content
    (``Dr. Smith/secret.pdf``, ``v1.2 draft/...``) continue as path characters rather than
    truncating and leaking the suffix. When no reliable boundary exists, scanning continues
    conservatively to avoid leaking path fragments.
    """
    length = len(text)
    quote = _quote_for_path_start(text, start)
    if quote is not None:
        close = text.find(quote, start)
        return close if close >= 0 else _line_end(text, start)
    specs = specs or _path_start_specs()
    index = start
    component_start = start
    while index < length:
        char = text[index]
        if char in "\r\n":
            break
        if char == '"':
            break
        if char in separators:
            component_start = index + 1
            index += 1
            continue
        if char == "?":
            if _query_follows(text, index, component_start):
                break
            # Otherwise fall through to punctuation handling so literal '?' in names works.
        if char == "#":
            if _hash_is_fragment(text, index, component_start):
                break
            index += 1
            continue
        if char == "&":
            if context == "query" and _amp_is_query_boundary(text, index):
                break
            index += 1
            continue
        if char == "=":
            index += 1
            continue
        if char in _PATH_TRAILING_PUNCT:
            run_end = index
            while run_end < length and text[run_end] in _PATH_TRAILING_PUNCT:
                run_end += 1
            if run_end >= length or text[run_end].isspace():
                if _punctuation_continues_path(text, start, component_start,
                                               index, run_end, separators):
                    index = run_end
                    continue
                break
            index = run_end
            continue
        if char in ";,:":
            if index + 1 >= length or text[index + 1].isspace():
                break
            index += 1
            continue
        if char in _PATH_CLOSERS:
            following = text[index + 1:index + 2]
            if not following or following.isspace() or following in ";,.":
                break
            index += 1
            continue
        if char in " \t\f\v":
            next_index = index
            while (next_index < length and text[next_index] in " \t\f\v"):
                next_index += 1
            if next_index >= length or text[next_index] in "\r\n":
                break
            if _path_starts_at(text, next_index, specs):
                break
            component_text = text[component_start:index]
            if not component_text.strip():
                break
            last_token = component_text.rsplit(None, 1)[-1]
            if _is_file_like_component(last_token):
                next_token, _ = _next_token(text, next_index)
                if not _token_continues_path(next_token):
                    break
            index = next_index
            continue
        index += 1
    return _trim_path_punctuation(text, index)


def _uri_path_is_local(tail: str, root=None) -> bool:
    if _DRIVE_AFTER_SLASH_RE.match(tail):
        return True
    if tail.startswith("\\\\"):
        return True
    match = re.match(r"^[\\/]+([^\\/\s?#\"'<>]+)", tail)
    segment = match.group(1).lower() if match else ""
    if segment in _URI_LOCAL_ROOTS:
        return True
    normalized_tail = tail.replace("\\", "/").lower()
    normalized_tail_no_lead = normalized_tail.lstrip("/")
    for candidate in _root_candidates(root):
        candidate_norm = candidate.replace("\\", "/").lower()
        if normalized_tail.startswith(candidate_norm) or \
                normalized_tail_no_lead.startswith(candidate_norm.lstrip("/")):
            return True
    return False


def _redact_non_http_uris(text: str, root=None) -> str:
    """Redact local filesystem paths embedded in non-HTTP URI schemes."""
    specs = _path_start_specs(root)
    position = 0
    while True:
        match = _URI_SCHEME_RE.search(text, position)
        if match is None:
            break
        scheme = match.group(1).lower()
        if scheme in ("http", "https", "file"):
            position = max(match.end(), position + 1)
            continue
        scheme_start = match.start()
        cursor = match.end()
        while (cursor < len(text)
               and text[cursor] not in "/\\?# \t\r\n\"'<>"):
            cursor += 1
        path_start = cursor
        if path_start >= len(text) or text[path_start] not in "/\\":
            position = max(cursor, match.end(), position + 1)
            continue
        tail = text[path_start:]
        if not _uri_path_is_local(tail, root):
            position = max(cursor, match.end(), position + 1)
            continue
        quote = _quote_for_path_start(text, scheme_start)
        if quote is not None:
            close = text.find(quote, path_start)
            path_end = close if close >= 0 else _line_end(text, path_start)
        else:
            path_end = _scan_path_span(
                text, path_start, _PATH_SEPARATORS, context="path", specs=specs
            )
        if path_end <= path_start:
            position = max(match.end(), position + 1)
            continue
        sep_char = text[path_start] if text[path_start] in "\\/" else "/"
        replacement = sep_char + LOCAL_PATH
        text = text[:path_start] + replacement + text[path_end:]
        position = path_start + len(replacement)
    return text


def _redact_file_urls(text: str, root=None) -> str:
    """Redact local and remote ``file:`` URL authorities and paths.

    Remote authorities may contain spaces (for example ``file://My Server/share/...``); the
    authority ends at the first path separator, query/fragment delimiter, quote, or structural
    boundary. Host-only unquoted authorities use a conservative token boundary so surrounding
    lowercase diagnostic prose remains intact while spaces in a server name are still hidden.
    """
    specs = _path_start_specs(root)
    pieces = []
    position = 0
    for match in _FILE_URL_PATH_RE.finditer(text):
        start = match.start()
        if start < position or _FILE_URL_REDACTED_RE.match(text, start):
            continue
        cursor = match.end()
        quote = _quote_for_path_start(text, start)
        quote_close = None
        if quote is not None:
            close = text.find(quote, cursor)
            quote_close = close if close >= 0 else _line_end(text, cursor)
        authority = ""
        remote = False
        path_start = None
        authority_end = cursor
        has_authority_prefix = False
        if text.startswith("//", cursor):
            has_authority_prefix = True
            sep_after = cursor + 2
        elif text.startswith("\\\\", cursor):
            has_authority_prefix = True
            sep_after = cursor + 2
        if has_authority_prefix:
            authority_start = sep_after
            index = sep_after
            limit = quote_close if quote_close is not None else len(text)
            while index < limit:
                char = text[index]
                if char in "/\\?#\n\r\"'<>":
                    break
                index += 1
            authority = text[authority_start:index]
            delimiter_index = index
            if delimiter_index < len(text) and text[delimiter_index] in "/\\":
                path_start = delimiter_index
            authority_end = delimiter_index
            stripped_authority = authority.strip()
            if (stripped_authority and stripped_authority.lower() != "localhost"
                    and not re.fullmatch(r"[A-Za-z]:", stripped_authority)):
                remote = True
        else:
            # file:/path, file:\path, or file:C:/path are local paths (no remote authority).
            path_start = cursor
            if not (text.startswith(("/", "\\"), cursor)
                    or re.match(r"[A-Za-z]:[\\/]", text[cursor:cursor + 3])):
                continue
        if remote:
            # Host-only remote file URL, e.g. file://fileserver or file://My Server.
            if path_start is None or path_start >= len(text) \
                    or text[path_start] not in "/\\":
                pieces.append(text[position:start])
                pieces.append(f"file://{REMOTE_HOST}")
                position = authority_end
                continue
        else:
            # Local file URL without a path (e.g. file://localhost) is left unchanged.
            if path_start is None or path_start >= len(text) \
                    or text[path_start] not in "/\\":
                continue
        if quote is not None:
            close = quote_close if quote_close is not None else -1
            path_end = close if close >= path_start else _line_end(text, path_start)
        else:
            path_end = _scan_path_span(
                text, path_start, _PATH_SEPARATORS, context="file_url", specs=specs
            )
        if path_end <= path_start:
            continue
        pieces.append(text[position:start])
        if remote:
            pieces.append(f"file://{REMOTE_HOST}/{LOCAL_PATH}")
        else:
            pieces.append(f"file:///{LOCAL_PATH}")
        position = path_end
    if not pieces:
        return text
    pieces.append(text[position:])
    return "".join(pieces)


def _http_url_spans(text: str) -> list[tuple[int, int, int | None]]:
    spans = []
    for match in _HTTP_URL_RE.finditer(text):
        token = match.group(0)
        delimiters = [pos for pos in (token.find("?"), token.find("#")) if pos >= 0]
        delimiter = match.start() + min(delimiters) if delimiters else None
        spans.append((match.start(), match.end(), delimiter))
    return spans


def _redact_standard_paths(text: str, root=None) -> str:
    specs = _path_start_specs(root)
    http_spans = _http_url_spans(text)
    pieces = []
    position = 0
    while True:
        start, kind = _find_next_path_start(text, position, specs)
        if start is None:
            break
        context = "path"
        skip = False
        for url_start, url_end, delimiter in http_spans:
            if url_start <= start < url_end:
                if delimiter is not None and start > delimiter:
                    context = "query"
                else:
                    skip = True
                break
        if skip:
            position = start + 1
            continue
        separators = frozenset("/") if kind in ("posix", "unc_fwd") else _PATH_SEPARATORS
        end = _scan_path_span(text, start, separators, context=context, specs=specs)
        if end <= start:
            position = start + 1
            continue
        pieces.append(text[position:start])
        pieces.append(LOCAL_PATH)
        position = end
    if not pieces:
        return text
    pieces.append(text[position:])
    return "".join(pieces)


# --------------------------------------------------------------------------------------
# Credential/query parsing
# --------------------------------------------------------------------------------------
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
    text = _CREDENTIAL_URL_RE.sub(lambda match: f"{match.group(1)}{REDACTED}@", text)
    text = _BEARER_RE.sub(f"Bearer {REDACTED}", text)
    text = _SENSITIVE_QUERY_RE.sub(lambda match: f"{match.group(1)}{REDACTED}", text)
    text = _redact_credential_strings(text)
    text = _redact_file_urls(text, root=root)
    text = _redact_non_http_uris(text, root=root)
    return _redact_standard_paths(text, root=root)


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
    found = []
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
