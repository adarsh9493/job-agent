"""Deterministic question-context model for Phase 2.1/2.2 (shadow mode).

This module extracts a small, pure, deterministic context representation from an
employer question's wording (plus optional authoritative catalog metadata). It is
foundational infrastructure only: nothing here authorizes answer reuse, and no
production authorization path consumes it. Exact-match authorization
from Phase 1 remains the only reuse path until a later phase is independently
accepted.

Design rules:
- Unknown stays unknown (``None``); qualifiers are never inferred from absence
  of evidence, except presence/absence cue slots (conditional, declaration)
  where the absence of any cue in the fully-inspected text is itself the result.
- Conflicting cues are represented explicitly (``"conflicting"`` / ``"mixed"`` /
  ``"multiple"``) and never normalized into an apparently equivalent value.
- Extraction is conservative and deterministic: fixed lexicons and regexes over
  case-folded text, no external service, no runtime model, no new dependencies.
- The context signature is a stable SHA-256 over a canonical JSON serialization
  (sorted keys, canonically ordered lists). It is distinct from, and must never
  replace or weaken, the Phase 1 content-bound approval fingerprints.
- No answer values are accepted or represented: inputs are question text and
  catalog metadata only.
- Catalog metadata is trusted only when it comes from a record resolved by ID
  against the validated catalog (or a dict verified byte-for-byte equal to that
  record). Arbitrary caller-supplied dictionaries are never trusted by shape.
- Numeric thresholds keep value, operator, unit, and currency independent:
  currency markers take precedence over duration words, and operators are the
  explicit ``exact``/``gt``/``gte``/``lt``/``lte``/``range`` set. No automatic
  unit conversions are performed.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from decimal import Decimal, InvalidOperation

CONTEXT_SCHEMA_VERSION = 2

_UNKNOWN = None

# --------------------------------------------------------------------------
# Lexicons (deterministic, versioned with this module)
# --------------------------------------------------------------------------

_NEGATION_RE = re.compile(
    r"\b(not|no|never|without|cannot|can't|can not|unable|unwilling|ineligible)\b"
    r"|n['’]t\b"
)
_AUXILIARY_START_RE = re.compile(
    r"^(do|does|did|are|is|was|were|will|would|can|could|have|has|had)\b"
)
_POSITIVE_PREDICATE_RE = re.compile(
    r"\b(willing|available|authorized|eligible|able|open to|comfortable)\b"
)

_FUTURE_RE = re.compile(
    r"\b(in the future|will you|will need|will require|future|eventually|later|"
    r"going forward|prospectively|at the time of (offer|hire|start))\b"
)
_NOW_RE = re.compile(
    r"\b(now|currently|at present|presently|today|current(ly)?\s+(require|need)|"
    r"do you now|are you currently)\b"
)

_REQUIRED_PHRASES = ("not required", "no requirement")
_REQUIRED_RE = re.compile(r"\b(required|requires|requirement|mandatory|must|essential|necessary)\b")
_OPTIONAL_RE = re.compile(r"\b(optional|voluntary)\b|\bif applicable\b")
_PREFERRED_RE = re.compile(r"\b(preferred|prefer|preference|nice to have|a plus)\b")

_COUNTRIES = {
    "united states": "united_states",
    "united states of america": "united_states",
    "u.s.": "united_states",
    "u.s.a.": "united_states",
    "usa": "united_states",
    "america": "united_states",
    "canada": "canada",
    "united kingdom": "united_kingdom",
    "uk": "united_kingdom",
    "britain": "united_kingdom",
    "england": "united_kingdom",
    "germany": "germany",
    "france": "france",
    "ireland": "ireland",
    "netherlands": "netherlands",
    "india": "india",
    "australia": "australia",
    "singapore": "singapore",
    "japan": "japan",
    "china": "china",
    "mexico": "mexico",
    "brazil": "brazil",
    "poland": "poland",
    "spain": "spain",
    "italy": "italy",
}
_US_STATES = {
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado",
    "connecticut", "delaware", "florida", "georgia", "hawaii", "idaho",
    "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana", "maine",
    "maryland", "massachusetts", "michigan", "minnesota", "mississippi",
    "missouri", "montana", "nebraska", "nevada", "new hampshire", "new jersey",
    "new mexico", "new york", "north carolina", "north dakota", "ohio",
    "oklahoma", "oregon", "pennsylvania", "rhode island", "south carolina",
    "south dakota", "tennessee", "texas", "utah", "vermont", "virginia",
    "washington", "west virginia", "wisconsin", "wyoming",
    "district of columbia",
}
_UNSPECIFIED_JURISDICTION_RE = re.compile(
    r"\b(this country|in this country|country where|work here|located here|in here)\b"
)

_SPONSORSHIP_RE = re.compile(r"\b(sponsorship|sponsor|visa sponsorship)\b")
_WORK_AUTH_RE = re.compile(
    r"\b(authorized to work|work authorization|legally authorized|right to work|"
    r"eligible to work|authorization to work|authorised to work)\b"
)
_VISA_STATUS_RE = re.compile(
    r"\b(visa status|visa type|immigration status|current visa|what visa)\b"
)

_RELOCATION_RE = re.compile(r"\b(relocate|relocating|relocation|move to|moving to)\b")
_TRAVEL_RE = re.compile(r"\b(travel|business trips?)\b")

_EMPLOYMENT_TYPES = (
    (re.compile(r"\bfull[-\s]?time\b"), "full_time"),
    (re.compile(r"\bpart[-\s]?time\b"), "part_time"),
    (re.compile(r"\bcontract(or|ing)?\b"), "contract"),
    (re.compile(r"\btemporary\b|\btemp\b"), "temporary"),
    (re.compile(r"\bintern(ship)?\b"), "internship"),
)

_NOTICE_RE = re.compile(r"\bnotice period|how much notice\b")
_START_RE = re.compile(
    r"\b(available to start|start date|when can you start|begin working|"
    r"able to start|earliest.*start)\b"
)
_SHIFT_RE = re.compile(r"\b(shift|night shift|rotating|weekend)\b")
_SCHEDULE_RE = re.compile(r"\b(work schedule|working hours|your schedule)\b")

_WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "eighty": 80, "ninety": 90,
}
_NUMBER_RE = re.compile(
    r"(?P<dollar>[$€£¥₹])?\s*"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?P<suffix>k|thousand|million|m|%|percent|years?|yrs|months?|weeks?|days?)?"
    r"(?P<plus>\+)?"
)
_WORD_NUMBER_RE = re.compile(
    r"\b(?P<word>" + "|".join(_WORD_NUMBERS) + r")\b"
    r"(?P<gap>\s+(?:or\s+more\s+)?)"
    r"(?P<unit>years?|yrs|months?|weeks?|days?|percent|%)\b"
)
_GTE_RE = re.compile(
    r"(greater than or equal to|more than or equal to|at least|no less than|"
    r"minimum of|at or above|or more|or above|or higher)"
)
_LTE_RE = re.compile(
    r"(less than or equal to|at most|up to|no more than|maximum of|or less|or below|or lower)"
)
_GT_PHRASE_RE = re.compile(r"\b(more than|greater than|exceeds|exceeding)\b")
_LT_PHRASE_RE = re.compile(r"\b(less than|fewer than)\b")
_OVER_IMMEDIATE_RE = re.compile(r"\bover(?:\s+(?:a|an|the))?\s*(?:[$€£¥₹]\s*)?$")
_UNDER_IMMEDIATE_RE = re.compile(r"\b(under|below)(?:\s+(?:a|an|the))?\s*(?:[$€£¥₹]\s*)?$")
_AFTER_GTE_RE = re.compile(r"\s*(or more|or above|or higher)\b")
_AFTER_LTE_RE = re.compile(r"\s*(or less|or below|or lower)\b")
_CURRENCY_CODES = frozenset({
    "usd", "eur", "gbp", "cad", "aud", "nzd", "chf", "jpy", "inr",
    "sek", "nok", "dkk", "pln", "cny", "mxn", "hkd", "sgd",
})
# Unambiguous symbols map to one code; ambiguous symbols map to the family of
# currencies using them and resolve only via explicit code or jurisdiction.
_CURRENCY_SYMBOLS = {"€": "EUR", "£": "GBP", "₹": "INR"}
_SYMBOL_FAMILIES = {
    "$": frozenset({"USD", "CAD", "AUD", "NZD", "MXN", "HKD", "SGD"}),
    "¥": frozenset({"JPY", "CNY"}),
    "€": frozenset({"EUR"}),
    "£": frozenset({"GBP"}),
    "₹": frozenset({"INR"}),
}
_SYMBOL_JURISDICTION_CODES = {
    "$": {"united_states": "USD", "canada": "CAD", "australia": "AUD"},
    "¥": {"japan": "JPY", "china": "CNY"},
}
_CURRENCY_WORDS = {
    "euros": "EUR", "euro": "EUR",
    "pounds": "GBP", "pound": "GBP", "sterling": "GBP",
}
_DOLLAR_WORDS = frozenset({"dollars", "dollar"})
# Ordinary English words that routinely sit next to amounts; never treated as
# unrecognized currency tokens (F-1 preservation is deliberately narrow).
_NON_TOKEN_WORDS = frozenset({
    "per", "pay", "the", "and", "but", "for", "you", "are", "our", "all",
    "any", "top", "min", "max", "avg", "est", "one", "two", "six", "ten",
    "yrs", "hrs", "mos", "wks", "day", "ago", "old", "off",
})
_MONETARY_CUES = (
    "salary", "compensation", "pay", "income", "wage", "earnings",
    "per year", "per annum", "annual", "annually",
    "per hour", "hourly", "per month", "monthly",
    "per week", "weekly", "per day", "daily",
)
_RANGE_CONNECTOR_RE = re.compile(
    r"^\s*(?:[-–—]|to)\s*-?\s*[$€£¥₹]?\s*(?:usd|eur|gbp|cad|aud)?\s*$"
)
_SEPARATOR_RE = re.compile(r"[,;.]|\b(?:and|but|or)\b")
_UNIT_WORD_RE = re.compile(
    r"(years?|yrs|months?|weeks?|days?)\b"
)

_EDUCATION_LEVELS = (
    (re.compile(r"\bprofession(al)? degree\b|\bj\.d\.\b|\bm\.d\.\b"), "professional_degree"),
    (re.compile(r"\bdoctorate\b|\bph\.?d\.?\b"), "doctorate"),
    (re.compile(r"\bmaster'?s?\b|\bmba\b"), "master"),
    (re.compile(r"\bbachelor'?s?\b|\bundergraduate degree\b"), "bachelor"),
    (re.compile(r"\bassociate'?s?\b|\bassociates?\b"), "associate"),
    (re.compile(r"\bhigh school\b|\bhighschool\b"), "high_school"),
)

_KNOWN_CERTS = {
    "pmp", "capm", "cissp", "ccna", "ccnp", "aws", "azure", "gcp",
    "compTIA".casefold(), "scrum", "six sigma", "cpa", "shrm", "cdl",
}
_CERT_PHRASE_RE = re.compile(
    r"\bcertificat(?:e|ion)(?:\s+in)?\s+([a-z0-9][a-z0-9\s+.#-]{0,40}?)(?:[?,.;]|$)"
    r"|\bcertified\s+in\s+([a-z0-9][a-z0-9\s+.#-]{0,40}?)(?:[?.!,;]|$)"
)
_ISSUER_RE = re.compile(r"\bissued by\s+([a-z][a-z\s-]{1,40}?)(?:[?,.;]|$)")

_MULTI_CUE_RE = re.compile(
    r"\b(select all that apply|check all that apply|choose all|multiple selections|"
    r"select any that apply)\b"
)
_SINGLE_CUE_RE = re.compile(r"\b(select one|choose one|pick one|select a single)\b")

_CONDITIONAL_RE = re.compile(
    r"(^|[.;,]\s*)(if|when applicable|only if|in the event)\b"
)
_DECLARATION_RE = re.compile(
    r"\b(i certify|i attest|i agree|i confirm that|declaration|"
    r"i hereby|to the best of my knowledge)\b"
)

_CARDINALITY_BY_ANSWER_TYPE = {
    "single_choice": "single",
    "multi_choice": "multiple",
}

# Fixed schema: every key is always present in an extracted context.
CONTEXT_KEYS = (
    "schema_version",
    "catalog_question_id",
    "answer_type",
    "polarity",
    "temporal_scope",
    "requirement_level",
    "jurisdiction",
    "intent",
    "mobility_scope",
    "employment_type",
    "availability_kind",
    "numeric_thresholds",
    "education_level",
    "license_type",
    "license_issuer",
    "certification_names",
    "cardinality",
    "conditional_present",
    "conditional_clause",
    "declaration_intent",
)


def _empty_context() -> dict:
    return {
        "schema_version": CONTEXT_SCHEMA_VERSION,
        "catalog_question_id": _UNKNOWN,
        "answer_type": _UNKNOWN,
        "polarity": _UNKNOWN,
        "temporal_scope": _UNKNOWN,
        "requirement_level": _UNKNOWN,
        "jurisdiction": _UNKNOWN,
        "intent": _UNKNOWN,
        "mobility_scope": _UNKNOWN,
        "employment_type": _UNKNOWN,
        "availability_kind": _UNKNOWN,
        "numeric_thresholds": [],
        "education_level": _UNKNOWN,
        "license_type": _UNKNOWN,
        "license_issuer": _UNKNOWN,
        "certification_names": [],
        "cardinality": _UNKNOWN,
        "conditional_present": _UNKNOWN,
        "conditional_clause": _UNKNOWN,
        "declaration_intent": _UNKNOWN,
    }


def _normalize_clause(text: str) -> str:
    return " ".join(str(text or "").casefold().split()).strip(" ?.")


def _extract_polarity(folded: str):
    segments = [s for s in re.split(r"\bbut\b|\band\b|[,;]", folded) if s.strip()]
    signals = []
    for segment in segments:
        if _NEGATION_RE.search(segment):
            signals.append("negative")
        elif _AUXILIARY_START_RE.search(segment.strip()) or _POSITIVE_PREDICATE_RE.search(segment):
            signals.append("positive")
    if not signals:
        return _UNKNOWN
    if len(set(signals)) > 1:
        return "conflicting"
    return signals[0]


def _extract_temporal(folded: str):
    has_future = bool(_FUTURE_RE.search(folded))
    has_now = bool(_NOW_RE.search(folded))
    if has_future and has_now:
        return "mixed"
    if has_future:
        return "future"
    if has_now:
        return "now"
    return _UNKNOWN


def _extract_requirement(folded: str):
    text = folded
    found_optional = bool(_OPTIONAL_RE.search(text))
    for phrase in _REQUIRED_PHRASES:
        if phrase in text:
            found_optional = True
            text = text.replace(phrase, " ")
    levels = set()
    if _REQUIRED_RE.search(text):
        levels.add("required")
    if found_optional:
        levels.add("optional")
    if _PREFERRED_RE.search(folded):
        levels.add("preferred")
    if not levels:
        return _UNKNOWN
    if len(levels) > 1:
        return "conflicting"
    return levels.pop()


def _jurisdiction_hits(folded: str):
    hits = set()
    for phrase, canonical in _COUNTRIES.items():
        if re.search(r"(?<![a-z])" + re.escape(phrase) + r"(?![a-z])", folded):
            hits.add(canonical)
    for state in _US_STATES:
        if re.search(r"\b" + re.escape(state) + r"\b", folded):
            hits.add(state.replace(" ", "_"))
    return hits


def _extract_jurisdiction(folded: str):
    hits = _jurisdiction_hits(folded)
    unspecified = bool(_UNSPECIFIED_JURISDICTION_RE.search(folded))
    if len(hits) > 1:
        return "conflicting"
    if hits:
        return hits.pop()
    if unspecified:
        return "unspecified_reference"
    return _UNKNOWN


def _extract_intent(folded: str):
    has_sponsorship = bool(_SPONSORSHIP_RE.search(folded))
    has_auth = bool(_WORK_AUTH_RE.search(folded))
    has_visa_status = bool(_VISA_STATUS_RE.search(folded))
    if has_sponsorship and (has_auth or has_visa_status):
        return "mixed"
    if has_sponsorship:
        return "sponsorship"
    if has_auth and has_visa_status:
        return "work_authorization_or_visa_status"
    if has_auth:
        return "work_authorization"
    if has_visa_status:
        return "visa_status"
    return _UNKNOWN


def _extract_mobility(folded: str):
    has_relocation = bool(_RELOCATION_RE.search(folded))
    has_travel = bool(_TRAVEL_RE.search(folded))
    if has_relocation and has_travel:
        return "both"
    if has_relocation:
        return "relocation"
    if has_travel:
        return "travel"
    return _UNKNOWN


def _extract_employment_type(folded: str):
    found = {label for pattern, label in _EMPLOYMENT_TYPES if pattern.search(folded)}
    if not found:
        return _UNKNOWN
    if len(found) > 1:
        return "multiple"
    return found.pop()


def _extract_availability(folded: str):
    kinds = set()
    if _NOTICE_RE.search(folded):
        kinds.add("notice_period")
    if _START_RE.search(folded):
        kinds.add("start_date")
    if _SHIFT_RE.search(folded):
        kinds.add("shift_work")
    if _SCHEDULE_RE.search(folded):
        kinds.add("schedule")
    if not kinds:
        return _UNKNOWN
    if len(kinds) > 1:
        return "multiple"
    return kinds.pop()


def _canonical_number(raw: str):
    try:
        value = Decimal(str(raw).replace(",", ""))
    except InvalidOperation:
        return None
    text = format(value.normalize(), "f")
    return text


def _is_than_or_equal_separator(folded: str, match) -> bool:
    return (
        match.group(0) == "or"
        and folded[match.end():].lstrip().startswith("equal")
    )


def _segment_bounds(folded: str, start: int, end: int,
                    prev_end: int, next_start) -> tuple:
    """Local clause scope for one numeric span.

    The scope starts after the last clause separator (comma/semicolon/period
    or the conjunctions ``and``/``but``/``or``) that follows the previous
    threshold, and ends at the first such separator after the span (or at the
    next threshold). ``than or equal`` composites are not split. Cues outside
    this scope belong to another threshold/clause and never leak in.
    """
    seg_start = max(0, prev_end)
    for match in _SEPARATOR_RE.finditer(folded, prev_end, start):
        if _is_than_or_equal_separator(folded, match):
            continue
        seg_start = match.end()
    limit = next_start if next_start is not None else len(folded)
    seg_end = limit
    for match in _SEPARATOR_RE.finditer(folded, end, limit):
        if _is_than_or_equal_separator(folded, match):
            continue
        seg_end = match.start()
        break
    return seg_start, seg_end


def _after_text(folded: str, end: int, next_start) -> str:
    limit = end + 28
    if next_start is not None:
        limit = min(limit, next_start)
    else:
        limit = min(limit, len(folded))
    raw = folded[end:limit]
    for sep in (",", ";", "."):
        pos = raw.find(sep)
        if pos != -1:
            raw = raw[:pos]
    return raw


def _is_negative(folded: str, start: int, prev_end: int) -> bool:
    """True when a ``-`` immediately before the span is a sign, not a range dash."""
    pos = start - 1
    if pos < prev_end or pos < 0 or folded[pos] != "-":
        return False
    if pos == 0:
        return True
    before = folded[pos - 1]
    return before.isspace() or before in "(,;:([><="


def _operator_for(folded: str, start: int, end: int, has_plus: bool,
                  seg_start: int, seg_end: int, next_start) -> str:
    before_text = folded[seg_start:start]
    after_text = _after_text(folded, end, next_start)
    if has_plus:
        return "gte"
    # Composite (>= / <=) phrases first: they contain gt/lt substrings.
    if ">=" in before_text or "≥" in before_text or after_text.lstrip().startswith(">="):
        return "gte"
    if "<=" in before_text or "≤" in before_text or after_text.lstrip().startswith("<="):
        return "lte"
    if _GTE_RE.search(before_text) or _AFTER_GTE_RE.match(after_text):
        return "gte"
    if _LTE_RE.search(before_text) or _AFTER_LTE_RE.match(after_text):
        return "lte"
    if ">" in before_text or after_text.lstrip().startswith(">"):
        return "gt"
    if "<" in before_text or after_text.lstrip().startswith("<"):
        return "lt"
    if _GT_PHRASE_RE.search(before_text) or _OVER_IMMEDIATE_RE.search(before_text.rstrip()):
        return "gt"
    if _LT_PHRASE_RE.search(before_text) or _UNDER_IMMEDIATE_RE.search(before_text.rstrip()):
        return "lt"
    return "exact"


_CHAIN_CONNECTORS = frozenset({"and", "or", "but"})


def _currency_gap_ok(gap: str) -> bool:
    """True when a gap contains only whitespace, separator punctuation, and
    currency symbols (letters/digits mean the chain is broken)."""
    for char in gap:
        if char.isspace() or char in "()[]{}:;,/-":
            continue
        if char in _SYMBOL_FAMILIES or unicodedata.category(char) == "Sc":
            continue
        return False
    return True


def _chain_evidence(before: str, after: str, amount_offset: int,
                    after_bounded_by_next: bool = False):
    """Collect code/symbol/unknown-word evidence from amount-adjacent chains.

    Walks words backwards from the amount and forwards past it. Chain
    elements may be separated only by punctuation/whitespace/symbols or by
    conjunction words (``and``/``or``/``but``), which act as connectors.
    Recognized codes and unknown tokens alike continue the chain so mixed
    evidence (``BTC and USD``, ``BTC/XXX``, ``USD, EUR, or GBP``) is collected
    whole and can conflict downstream; an ordinary-English word or a broken
    gap ends the chain. Symbols are collected only from traversed gaps and
    the amount span itself, never from later unrelated text. Returns
    ``(explicit_codes, symbols, unknown_words, unknown_symbol_chars)``.
    """
    explicit = set()
    symbols = set()
    unknown_words = set()
    unknown_symbols = set()

    def _collect_gap_symbols(gap):
        for char in gap:
            if char in _SYMBOL_FAMILIES:
                symbols.add(char)
            elif unicodedata.category(char) == "Sc":
                unknown_symbols.add(char)

    def _handle_word(word) -> bool:
        """Record one chain word; return False when the chain breaks."""
        if word in _CHAIN_CONNECTORS or len(word) <= 2:
            return True
        if word in _CURRENCY_CODES:
            explicit.add(word.upper())
            return True
        if word in _CURRENCY_WORDS:
            explicit.add(_CURRENCY_WORDS[word])
            return True
        if word in _DOLLAR_WORDS:
            symbols.add("$")
            return True
        if (len(word) == 3 and word not in _CURRENCY_CODES
                and word not in _CURRENCY_WORDS and word not in _DOLLAR_WORDS
                and word not in _NON_TOKEN_WORDS):
            unknown_words.add(word.upper())
            return True
        return False

    _collect_gap_symbols(before[amount_offset:])
    before_words = [
        match for match in re.finditer(r"[a-z]+", before)
        if match.end() <= amount_offset
    ]
    boundary = amount_offset
    for match in reversed(before_words):
        gap = before[match.end():boundary]
        if not _currency_gap_ok(gap):
            break
        _collect_gap_symbols(gap)
        if not _handle_word(match.group(0)):
            break
        boundary = match.start()

    boundary = 0
    for match in re.finditer(r"[a-z]+", after):
        # A token ending exactly where the next amount begins prefixes that
        # amount, not this one (e.g. the EUR in "80000 and EUR 90000").
        if after_bounded_by_next and match.end() == len(after):
            break
        gap = after[boundary:match.start()]
        if not _currency_gap_ok(gap):
            break
        _collect_gap_symbols(gap)
        if not _handle_word(match.group(0)):
            break
        boundary = match.end()
    return explicit, symbols, unknown_words, unknown_symbols


def _unknown_currency_tokens(unknown_words, unknown_symbols, scope_text: str,
                             scaled: bool) -> set:
    """Canonical ``UNKNOWN:<TOKEN>`` values from collected chain evidence.

    Symbol evidence (Unicode ``Sc`` outside the supported families) always
    counts; word evidence counts only with monetary cues in the currency
    scope or a scaled amount, so ordinary English stays untouched. Tokens
    are never converted to a recognized currency.
    """
    tokens = {f"UNKNOWN:{char}" for char in unknown_symbols}
    if scaled or any(cue in scope_text for cue in _MONETARY_CUES):
        tokens.update(f"UNKNOWN:{word}" for word in unknown_words)
    return tokens


def _currency_for_span(folded: str, start: int, end: int,
                       seg_start: int, seg_end: int, jurisdiction, scaled: bool = False,
                       prev_end: int = 0, next_start=None):
    """Return ``(currency, has_marker)`` scoped to one amount.

    Currency evidence is gathered within a currency scope: the same sentence
    as the amount, bounded by the previous/next amount. Commas, semicolons,
    slashes, parentheses, and conjunctions inside that scope do not discard
    evidence (F-225-A); sentence boundaries (``.``/``?``/``!``) and other
    amounts do bound it, so evidence never leaks across thresholds.

    Explicit ISO codes are definitive. Unambiguous symbols (€/£/₹) are
    definitive. Ambiguous symbols ($/¥) resolve only through an explicit code
    in the same span or a single resolved jurisdiction (US→USD, Canada→CAD,
    Australia→AUD, Japan→JPY, China→CNY); otherwise the currency stays
    unknown (``None``) while the marker still makes the unit monetary.
    Symbol/code or multi-code conflicts yield ``"conflicting"``. Unrecognized
    adjacent currency evidence (e.g. ``BTC``, ``₿``) is preserved as a
    canonical ``UNKNOWN:<TOKEN>`` value, distinct from absent currency and
    from every recognized code; mixing it with other evidence conflicts.
    """
    scope_start = max(0, prev_end)
    for match in re.finditer(r"[.!?]", folded[prev_end:start]):
        scope_start = prev_end + match.end()
    scope_end_limit = next_start if next_start is not None else len(folded)
    scope_end = scope_end_limit
    sentence_match = re.search(r"[.!?]", folded[end:scope_end_limit])
    if sentence_match:
        scope_end = end + sentence_match.start()
    # Monetary-cue gating uses the full sentence (cues only, never evidence
    # collection), so a shared suffix ("... and BTC 90000 salary per year")
    # still counts as monetary context for an earlier amount's local token.
    gate_match = re.search(r"[.!?]", folded[end:])
    gate_end = end + gate_match.start() if gate_match else len(folded)
    gate_text = folded[scope_start:gate_end]
    before = folded[max(scope_start, start - 40):end]
    after = folded[end:scope_end][:40]
    amount_offset = start - max(scope_start, start - 40)
    explicit, symbols, unknown_words, unknown_symbols = _chain_evidence(
        before, after, amount_offset,
        after_bounded_by_next=next_start is not None,
    )
    unknown = _unknown_currency_tokens(
        unknown_words, unknown_symbols, gate_text, scaled
    )
    families = [_SYMBOL_FAMILIES[symbol] for symbol in symbols]
    if len(explicit) > 1:
        return "conflicting", True
    if explicit and any(code not in family for family in families for code in explicit):
        return "conflicting", True
    if unknown and (explicit or symbols):
        return "conflicting", True
    if len(unknown) > 1:
        return "conflicting", True
    if explicit:
        return explicit.pop(), True
    if unknown:
        return unknown.pop(), True
    if not symbols:
        return None, False
    if len(symbols) > 1:
        return "conflicting", True
    symbol = symbols.pop()
    if symbol in _CURRENCY_SYMBOLS:
        return _CURRENCY_SYMBOLS[symbol], True
    code = _SYMBOL_JURISDICTION_CODES.get(symbol, {}).get(jurisdiction)
    return code, True


def _currency_period_unit(segment: str) -> str:
    hits = set()
    if "per hour" in segment or "hourly" in segment or "an hour" in segment or "per hr" in segment:
        hits.add("currency_hourly")
    if "per month" in segment or "monthly" in segment or "a month" in segment or "per mo" in segment:
        hits.add("currency_monthly")
    if "per week" in segment or "weekly" in segment or "a week" in segment:
        hits.add("currency_weekly")
    if "per day" in segment or "daily" in segment or "a day" in segment:
        hits.add("currency_daily")
    if ("per year" in segment or "per annum" in segment or "annual" in segment
            or "annually" in segment or "a year" in segment):
        hits.add("currency_annual")
    if len(hits) > 1:
        return "conflicting"
    if hits:
        return hits.pop()
    return "currency"


def _unit_and_currency(folded: str, start: int, end: int, suffix,
                       seg_start: int, seg_end: int, jurisdiction,
                       prev_end: int = 0, next_start=None):
    """Return ``(unit, currency)`` for a numeric span within its local segment.

    Currency markers take precedence over duration suffixes/words: in
    ``$80,000 per year`` the unit is a currency period, never ``years``.
    Value, unit, and currency stay independent; no unit conversion occurs.
    """
    suffix = (suffix or "").casefold()
    if suffix in ("%", "percent"):
        return "percent", None
    segment = folded[seg_start:seg_end]
    scaled = suffix in ("k", "thousand", "million", "m")
    currency, has_marker = _currency_for_span(
        folded, start, end, seg_start, seg_end, jurisdiction, scaled=scaled,
        prev_end=prev_end, next_start=next_start,
    )
    salary_context = any(
        cue in segment
        for cue in ("salary", "compensation", "pay of", "expected pay")
    )
    if has_marker or scaled or salary_context:
        # A following bare duration word ("per year") selects the currency
        # period; it must never relabel money as a duration. Scaled "k"/"m"
        # suffixes without any marker keep currency unknown (None).
        return _currency_period_unit(segment), currency
    if suffix in ("year", "years", "yrs"):
        return "years", None
    if suffix in ("month", "months"):
        return "months", None
    if suffix in ("week", "weeks"):
        return "weeks", None
    if suffix in ("day", "days"):
        return "days", None
    match = _UNIT_WORD_RE.search(folded[end:seg_end])
    if match:
        word = match.group(1)
        return {"year": "years", "years": "years", "yrs": "years",
                "month": "months", "months": "months",
                "week": "weeks", "weeks": "weeks",
                "day": "days", "days": "days"}[word], None
    after = folded[end:seg_end]
    if "%" in after[:4] or " percent" in after[:16]:
        return "percent", None
    return _UNKNOWN, None


def _scale_number(raw_value: str, raw_suffix: str) -> str:
    if raw_suffix == "k" or raw_suffix == "thousand":
        return format((Decimal(raw_value) * 1000).normalize(), "f")
    if raw_suffix in ("million", "m"):
        return format((Decimal(raw_value) * 1000000).normalize(), "f")
    return raw_value


def _extract_numeric_thresholds(folded: str) -> list:
    entries = []
    consumed = []
    matches = list(_NUMBER_RE.finditer(folded))
    jurisdiction = _extract_jurisdiction(folded)
    index = 0
    while index < len(matches):
        match = matches[index]
        start, end = match.start(), match.end()
        if any(start < c_end and end > c_start for c_start, c_end in consumed):
            index += 1
            continue
        value = _canonical_number(match.group("num"))
        if value is None:
            index += 1
            continue
        suffix = (match.group("suffix") or "").casefold()
        has_plus = bool(match.group("plus"))
        prev_end = matches[index - 1].end() if index > 0 else 0
        next_start = matches[index + 1].start() if index + 1 < len(matches) else None
        seg_start, seg_end = _segment_bounds(folded, start, end, prev_end, next_start)
        negative = _is_negative(folded, start, prev_end)
        signed_value = f"-{value}" if negative else value
        # Range merge: "<num> - <num>", "<num> to <num>", or "between <num> and <num>".
        if index + 1 < len(matches):
            nxt = matches[index + 1]
            connector = folded[end:nxt.start()]
            between_range = (
                connector.strip() in ("and", "and -")
                and "between" in folded[max(seg_start, start - 16):start]
            )
            nxt_value = _canonical_number(nxt.group("num"))
            if nxt_value is not None and (
                _RANGE_CONNECTOR_RE.match(connector) or between_range
            ):
                nxt_suffix = (nxt.group("suffix") or "").casefold()
                dash_connector = connector.strip().startswith(("-", "–", "—"))
                nxt_negative = (
                    _is_negative(folded, nxt.start(), end) and not dash_connector
                )
                if nxt_negative:
                    nxt_value = f"-{nxt_value}"
                range_value = _scale_number(signed_value, suffix)
                # Second bound inherits the first bound's scale when it has
                # no scale suffix of its own (e.g. "$80-100k per year").
                range_nxt = _scale_number(nxt_value, nxt_suffix or suffix)
                range_next_start = (
                    matches[index + 2].start() if index + 2 < len(matches) else None
                )
                _, range_seg_end = _segment_bounds(
                    folded, nxt.start(), nxt.end(), end, range_next_start
                )
                unit, currency = _unit_and_currency(
                    folded, start, nxt.end(), nxt_suffix or suffix,
                    seg_start, range_seg_end, jurisdiction,
                    prev_end=prev_end, next_start=range_next_start,
                )
                entries.append({
                    "value": f"{range_value}-{range_nxt}",
                    "operator": "range",
                    "unit": unit,
                    "currency": currency,
                })
                consumed.append((start, nxt.end()))
                index += 2
                continue
        value = _scale_number(signed_value, suffix)
        unit, currency = _unit_and_currency(
            folded, start, end, suffix, seg_start, seg_end, jurisdiction,
            prev_end=prev_end, next_start=next_start,
        )
        entries.append({
            "value": value,
            "operator": _operator_for(
                folded, start, end, has_plus, seg_start, seg_end, next_start
            ),
            "unit": unit,
            "currency": currency,
        })
        consumed.append((start, end))
        index += 1
    word_matches = list(_WORD_NUMBER_RE.finditer(folded))
    for word_index, word_match in enumerate(word_matches):
        start, end = word_match.start(), word_match.end()
        if any(start < c_end and end > c_start for c_start, c_end in consumed):
            continue
        unit_word = word_match.group("unit").casefold()
        unit = {"year": "years", "years": "years", "yrs": "years",
                "month": "months", "months": "months", "week": "weeks",
                "weeks": "weeks", "day": "days", "days": "days",
                "percent": "percent", "%": "percent"}[unit_word]
        prev_end = word_matches[word_index - 1].end() if word_index > 0 else 0
        next_start = (
            word_matches[word_index + 1].start()
            if word_index + 1 < len(word_matches) else None
        )
        seg_start, seg_end = _segment_bounds(folded, start, end, prev_end, next_start)
        has_plus = "or more" in folded[start:end + 10]
        entries.append({
            "value": str(_WORD_NUMBERS[word_match.group("word").casefold()]),
            "operator": _operator_for(
                folded, start, end, has_plus, seg_start, seg_end, next_start
            ),
            "unit": unit,
            "currency": None,
        })
        consumed.append((start, end))
    entries.sort(key=lambda e: (e["value"], e["operator"], str(e["unit"]), str(e["currency"])))
    return entries


def _extract_education_level(folded: str):
    found = {label for pattern, label in _EDUCATION_LEVELS if pattern.search(folded)}
    if not found:
        return _UNKNOWN
    if len(found) > 1:
        return "multiple"
    return found.pop()


def _extract_license(folded: str):
    hits = set()
    commercial_spans = [
        m.span() for m in re.finditer(r"\b(commercial driver'?s license|commercial drivers license|commercial driver|cdl)\b", folded)
    ]
    if commercial_spans:
        hits.add("commercial_drivers_license")
    for match in re.finditer(r"\b(driver'?s license|drivers license|driving licence|driver licence)\b", folded):
        if any(match.start() < end and match.end() > start for start, end in commercial_spans):
            continue
        hits.add("drivers_license")
    if "forklift" in folded and "licen" in folded:
        hits.add("forklift_license")
    if re.search(r"\bmotorcycle licen[sc]e\b", folded):
        hits.add("motorcycle_license")
    if not hits:
        filler = {
            "do", "you", "have", "has", "a", "an", "the", "valid", "current",
            "your", "need", "required", "hold", "possess", "is", "are",
        }
        for lic in re.finditer(r"\blicen[sc]e\b", folded):
            before = folded[max(0, lic.start() - 60):lic.start()]
            words = re.findall(r"[a-z][a-z-]*", before)
            tail = words[-4:]
            while tail and tail[0] in filler:
                tail.pop(0)
            if tail and not any(w in filler for w in tail):
                hits.add("_".join(tail))
                break
    if not hits:
        return _UNKNOWN
    if len(hits) > 1:
        return "multiple"
    return hits.pop()


def _extract_certifications(folded: str) -> list:
    names = set()
    for match in _CERT_PHRASE_RE.finditer(folded):
        phrase = match.group(1) or match.group(2) or ""
        phrase = " ".join(phrase.split())
        for stop in (" required", " preferred", " certification", " certificate"):
            if phrase.endswith(stop):
                phrase = phrase[: -len(stop)]
        if phrase and len(phrase) <= 40:
            names.add(phrase)
    for cert in _KNOWN_CERTS:
        if re.search(r"\b" + re.escape(cert) + r"\b", folded):
            names.add(cert)
    return sorted(names)


def _extract_cardinality(folded: str, trusted_catalog_question):
    text_signal = _UNKNOWN
    if _MULTI_CUE_RE.search(folded):
        text_signal = "multiple"
    if _SINGLE_CUE_RE.search(folded):
        text_signal = "conflicting" if text_signal == "multiple" else "single"
    catalog_signal = _UNKNOWN
    if isinstance(trusted_catalog_question, dict):
        catalog_signal = _CARDINALITY_BY_ANSWER_TYPE.get(
            str(trusted_catalog_question.get("answer_type") or ""), _UNKNOWN
        )
    if catalog_signal is not _UNKNOWN:
        if text_signal is not _UNKNOWN and text_signal != catalog_signal:
            return "conflicting"
        return catalog_signal
    return text_signal


def _resolve_trusted_catalog_question(*, catalog_question=None,
                                      catalog_question_id=None, _test_catalog=None):
    """Resolve one authoritative catalog record, or ``None`` (fail closed).

    Trust boundary (Phase 2.2.2): the only authoritative catalog reachable
    through the public API is the shipped catalog loaded/validated by
    ``question_catalog_service.load_catalog()``. A caller-supplied catalog
    dictionary can never become authoritative through ordinary inputs; it is
    accepted only via the explicitly test-only ``_test_catalog`` seam of the
    private ``_test_only_extract_question_context`` helper, which production
    entry points do not expose. A supplied ``catalog_question`` dict is
    accepted only when exactly equal to the resolved record; fabricated,
    partial, modified, conflicting, or unknown identities fail closed.
    Structural validation alone is never treated as proof of origin.
    """
    if catalog_question is None and catalog_question_id is None:
        return None
    requested_id = None
    if catalog_question_id is not None:
        if not isinstance(catalog_question_id, str) or not catalog_question_id.strip():
            return None
        requested_id = catalog_question_id.strip()
    if catalog_question is not None:
        if not isinstance(catalog_question, dict):
            return None
        dict_id = catalog_question.get("id")
        if not isinstance(dict_id, str) or not dict_id.strip():
            return None
        dict_id = dict_id.strip()
        if requested_id is not None and dict_id != requested_id:
            return None
        requested_id = dict_id
    try:
        try:
            from . import question_catalog_service as catalog_service
        except Exception:  # pragma: no cover - import-path fallback
            from services import question_catalog_service as catalog_service  # type: ignore
        if _test_catalog is None:
            loaded = catalog_service.load_catalog()
        else:
            loaded = catalog_service.validate_catalog(_test_catalog)
        record = None
        for question in loaded.get("questions") or []:
            if isinstance(question, dict) and question.get("id") == requested_id:
                record = question
                break
        if record is None:
            return None
        if catalog_question is not None and catalog_question != record:
            return None
        return record
    except Exception:
        return None


def extract_question_context(question_text, *, catalog_question=None,
                             catalog_question_id=None) -> dict:
    """Extract the deterministic context representation for one employer question.

    Catalog metadata is taken only from a record resolved by canonical ID
    against the shipped catalog loaded/validated by
    ``question_catalog_service.load_catalog()`` (``catalog_question_id``), or
    from a ``catalog_question`` dict verified exactly equal to that record.
    There is deliberately no ``catalog=`` parameter: a caller-supplied
    catalog dictionary can never become authoritative through this API.
    Employer question text can never supply catalog metadata, and
    untrusted/conflicting identities fail closed to unknown (``None``). All
    wording dimensions are extracted from ``question_text`` itself. The
    result always contains exactly ``CONTEXT_KEYS``.
    """
    return _extract_question_context_impl(
        question_text, catalog_question=catalog_question,
        catalog_question_id=catalog_question_id, _test_catalog=None,
    )


def _test_only_extract_question_context(question_text, *, catalog_question=None,
                                        catalog_question_id=None, test_catalog=None) -> dict:
    """Test-only seam: extract against a caller-supplied synthetic catalog.

    Private by name and unreachable from the public API above; exists solely
    so unit tests can exercise resolution against synthetic catalogs. Never
    call from production code.
    """
    return _extract_question_context_impl(
        question_text, catalog_question=catalog_question,
        catalog_question_id=catalog_question_id, _test_catalog=test_catalog,
    )


def _extract_question_context_impl(question_text, *, catalog_question=None,
                                   catalog_question_id=None, _test_catalog=None) -> dict:
    context = _empty_context()
    raw = str(question_text or "")
    if not raw.strip():
        return context
    folded = raw.casefold()

    trusted_catalog_question = _resolve_trusted_catalog_question(
        catalog_question=catalog_question,
        catalog_question_id=catalog_question_id,
        _test_catalog=_test_catalog,
    )
    if isinstance(trusted_catalog_question, dict):
        qid = trusted_catalog_question.get("id")
        context["catalog_question_id"] = (
            str(qid).strip() if isinstance(qid, str) and qid.strip() else _UNKNOWN
        )
        atype = trusted_catalog_question.get("answer_type")
        context["answer_type"] = (
            str(atype).strip() if isinstance(atype, str) and atype.strip() else _UNKNOWN
        )

    context["polarity"] = _extract_polarity(folded)
    context["temporal_scope"] = _extract_temporal(folded)
    context["requirement_level"] = _extract_requirement(folded)
    context["jurisdiction"] = _extract_jurisdiction(folded)
    context["intent"] = _extract_intent(folded)
    context["mobility_scope"] = _extract_mobility(folded)
    context["employment_type"] = _extract_employment_type(folded)
    context["availability_kind"] = _extract_availability(folded)
    context["numeric_thresholds"] = _extract_numeric_thresholds(folded)
    context["education_level"] = _extract_education_level(folded)
    context["license_type"] = _extract_license(folded)
    issuer_match = _ISSUER_RE.search(folded)
    if issuer_match:
        context["license_issuer"] = _normalize_clause(issuer_match.group(1)) or _UNKNOWN
    context["certification_names"] = _extract_certifications(folded)
    context["cardinality"] = _extract_cardinality(folded, trusted_catalog_question)

    conditional_match = _CONDITIONAL_RE.search(folded)
    catalog_conditional = bool(
        isinstance(trusted_catalog_question, dict)
        and trusted_catalog_question.get("conditional_on")
    )
    if catalog_conditional:
        context["conditional_present"] = True
    else:
        context["conditional_present"] = bool(conditional_match)
    if conditional_match:
        clause_start = conditional_match.start(2)
        context["conditional_clause"] = (
            _normalize_clause(folded[clause_start:]) or _UNKNOWN
        )
    context["declaration_intent"] = bool(_DECLARATION_RE.search(folded))
    return context


_OPERATOR_ALIASES = {"at_least": "gte", "at_most": "lte"}
_ALLOWED_OPERATORS = frozenset({"exact", "gt", "gte", "lt", "lte", "range"})


def _canonical_currency(value):
    """Canonical currency without silently dropping extracted information.

    Recognized codes/symbols normalize to their code (ambiguous ``$``/``¥``
    stay unknown, matching extraction); ``"conflicting"`` is preserved; any
    other non-empty value is preserved (uppercased) so it stays distinct
    from unknown instead of collapsing into it.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text in _CURRENCY_SYMBOLS:
        return _CURRENCY_SYMBOLS[text]
    if text in ("$", "¥"):
        return None
    if len(text) == 1 and unicodedata.category(text) == "Sc":
        return f"UNKNOWN:{text}"
    folded = text.casefold()
    if folded == "conflicting":
        return "conflicting"
    if folded in _CURRENCY_WORDS:
        return _CURRENCY_WORDS[folded]
    return text.upper()


def _canonical_thresholds(value) -> list:
    entries = []
    if isinstance(value, list):
        for item in value:
            if not isinstance(item, dict):
                continue
            raw_operator = str(item.get("operator") or "").strip().casefold()
            operator = _OPERATOR_ALIASES.get(raw_operator, raw_operator) or _UNKNOWN
            entries.append({
                "value": str(item.get("value") or ""),
                "operator": operator,
                "unit": item.get("unit") if isinstance(item.get("unit"), str) and item.get("unit") else _UNKNOWN,
                "currency": _canonical_currency(item.get("currency")),
            })
    entries.sort(key=lambda e: (e["value"], str(e["operator"]), str(e["unit"]), str(e["currency"])))
    return entries


def canonical_context(context) -> dict:
    """Rebuild a context dict with exactly the schema keys, canonical ordering.

    Lists are sorted, missing/invalid values become explicit ``None``, and
    unknown keys are dropped. This makes the representation independent of
    dictionary insertion order while preserving unknown/conflicting markers.
    """
    source = context if isinstance(context, dict) else {}
    out = _empty_context()
    out["schema_version"] = CONTEXT_SCHEMA_VERSION
    for key in (
        "catalog_question_id", "answer_type", "polarity", "temporal_scope",
        "requirement_level", "jurisdiction", "intent", "mobility_scope",
        "employment_type", "availability_kind", "education_level",
        "license_type", "license_issuer", "cardinality", "conditional_clause",
    ):
        value = source.get(key)
        out[key] = value if isinstance(value, str) and value else _UNKNOWN
    for key in ("conditional_present", "declaration_intent"):
        value = source.get(key)
        out[key] = value if isinstance(value, bool) else _UNKNOWN
    out["numeric_thresholds"] = _canonical_thresholds(source.get("numeric_thresholds"))
    names = source.get("certification_names")
    out["certification_names"] = (
        sorted({str(n) for n in names if isinstance(n, str) and n}) if isinstance(names, list) else []
    )
    return out


def canonical_context_json(context) -> str:
    """Stable canonical JSON serialization of a context representation."""
    return json.dumps(
        canonical_context(context), sort_keys=True,
        separators=(",", ":"), ensure_ascii=True,
    )


def context_signature(context) -> str:
    """SHA-256 signature over the canonical context serialization.

    Distinct from Phase 1 approval fingerprints: derived from current question
    context only, never from answer values or approval records.
    """
    return hashlib.sha256(canonical_context_json(context).encode("utf-8")).hexdigest()


def question_context_signature(question_text, *, catalog_question=None,
                               catalog_question_id=None) -> str:
    """Convenience: extract context from question text and sign it."""
    return context_signature(
        extract_question_context(
            question_text, catalog_question=catalog_question,
            catalog_question_id=catalog_question_id,
        )
    )
