#!/usr/bin/env python
"""Verify tailored resume and cover-letter PDFs before upload."""

import argparse
import itertools
import json
import re
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

try:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError
except ImportError:
    from PyPDF2 import PdfReader
    from PyPDF2.errors import PdfReadError

RUNTIME_DIR = Path(__file__).resolve().parents[1] / "runtime"
SERVICES_DIR = Path(__file__).resolve().parents[1] / "services"
for _entry in (str(RUNTIME_DIR), str(SERVICES_DIR)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)
from profile_paths import profile_json  # noqa: E402
import cli_privacy  # noqa: E402
import experience_model  # noqa: E402

PROFILE_PATH = profile_json()

_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|"
    r"dec(?:ember)?)"
)
_DATE_PART = rf"(?:{_MONTH}\.?\s+\d{{4}}|\d{{1,2}}/\d{{2,4}}|\d{{4}})"
_PRESENT = r"(?:present|current|now)"
_DATE_RANGE = rf"(?:{_DATE_PART}\s*(?:[-–—]|to)\s*(?:{_DATE_PART}|{_PRESENT}))"
_DATE_SPAN_RE = re.compile(rf"{_DATE_RANGE}|{_DATE_PART}", re.IGNORECASE)


def _normalise_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


def _normalise_dates_text(text: str) -> str:
    normalised = _normalise_text(text)
    normalised = normalised.replace("–", "-").replace("—", "-")
    # PDF line breaks can split hyphenated words ("proof-of-\nconcept");
    # re-join them so phrases match the unwrapped source text.
    return re.sub(r"([a-z0-9])-\s+([a-z])", r"\1-\2", normalised)


def _phrase_in(compact: str, phrase: str) -> bool:
    wanted = _normalise_dates_text(phrase)
    return bool(wanted) and wanted in compact


def _phrase_positions(compact: str, phrase: str, *, boundaries: bool = False) -> list[tuple[int, int]]:
    wanted = _normalise_dates_text(phrase)
    if not wanted:
        return []
    if boundaries:
        pattern = re.compile(
            r"(?<![a-z0-9])" + re.escape(wanted) + r"(?![a-z0-9])"
        )
        return [(match.start(), match.end()) for match in pattern.finditer(compact)]
    positions = []
    start = 0
    while True:
        found = compact.find(wanted, start)
        if found < 0:
            break
        positions.append((found, found + len(wanted)))
        start = found + 1
    return positions


def _ordered_pair_count(compact: str, first: str, second: str) -> int:
    a = _normalise_dates_text(first)
    b = _normalise_dates_text(second)
    if not a or not b:
        return 0
    count = 0
    seen = set()
    for x, y in ((a, b), (b, a)):
        if (x, y) in seen:
            continue
        seen.add((x, y))
        pattern = re.escape(x) + r"[^a-z0-9]{0,80}" + re.escape(y)
        count += len(re.findall(pattern, compact))
    return count


def _ordered_pair_exists(compact: str, first: str, second: str) -> bool:
    return _ordered_pair_count(compact, first, second) > 0


def _punct_gap(gap: str, max_gap: int = 80) -> bool:
    return len(gap) <= max_gap and re.fullmatch(r"[^a-z0-9]*", gap) is not None


def _date_spans(compact: str) -> list[tuple[int, int, str]]:
    return [
        (match.start(), match.end(), match.group(0).strip())
        for match in _DATE_SPAN_RE.finditer(compact)
    ]


def _adjacent_dates(compact: str, position: tuple[int, int],
                    spans: list[tuple[int, int, str]]) -> list[str]:
    start, end = position
    adjacent = []
    for span_start, span_end, value in spans:
        if span_end <= start and _punct_gap(compact[span_end:start]):
            adjacent.append(value)
        elif span_start >= end and _punct_gap(compact[end:span_start]):
            adjacent.append(value)
    return adjacent


def _role_label(role: dict) -> str:
    return " / ".join(
        part for part in (role.get("title", ""), role.get("employer", "")) if part
    ) or "employment entry"


def _field_permutation_matches(compact: str, fields: list[str],
                               *, max_gap: int = 80) -> list[tuple[int, int]]:
    cleaned = [field for field in dict.fromkeys(fields) if field]
    if not cleaned:
        return []
    matches = []
    gap_pattern = rf"[^a-z0-9]{{0,{max_gap}}}"
    for permutation in set(itertools.permutations(cleaned)):
        pattern = re.compile(gap_pattern.join(re.escape(field) for field in permutation))
        for match in pattern.finditer(compact):
            matches.append((match.start(), match.end()))
    return sorted(set(matches))


def _role_composite_fields(role: dict) -> list[str]:
    fields = []
    for key in ("title", "dates", "employer"):
        value = _normalise_dates_text(role.get(key, ""))
        if value:
            fields.append(value)
    return fields


def _heading_observations(compact: str, roles: list[dict]) -> tuple[list[str], Counter]:
    """Locate title/date headings and compare them with every expected employment record."""
    spans = _date_spans(compact)
    errors: list[str] = []
    observed: Counter = Counter()
    expected: Counter = Counter()
    display_titles: dict[str, str] = {}
    display_dates: dict[str, str] = {}
    titles_with_dates = []
    for role in roles:
        title = _normalise_dates_text(role.get("title", ""))
        dates = _normalise_dates_text(role.get("dates", ""))
        if title and dates:
            expected[(title, dates)] += 1
            display_titles.setdefault(title, str(role.get("title", "")).strip())
            display_dates.setdefault(dates, str(role.get("dates", "")).strip())
            if title not in titles_with_dates:
                titles_with_dates.append(title)

    def title_label(value: str) -> str:
        return display_titles.get(value, value)

    def date_label(value: str) -> str:
        return display_dates.get(value, value)

    for title in titles_with_dates:
        for position in _phrase_positions(compact, title, boundaries=True):
            adjacent = _adjacent_dates(compact, position, spans)
            if not adjacent:
                continue
            unique_dates = list(dict.fromkeys(_normalise_dates_text(item)
                                              for item in adjacent if item))
            if len(unique_dates) > 1:
                errors.append(
                    f"multiple employment dates are adjacent to role "
                    f"{title_label(title)!r}: "
                    + ", ".join(date_label(item) for item in unique_dates)
                )
                continue
            observed[(title, unique_dates[0])] += 1

    remaining = Counter(expected)
    for signature, count in observed.items():
        title, observed_dates = signature
        matching_expected = expected.get((title, observed_dates), 0)
        matched = min(count, matching_expected)
        if matched:
            remaining[(title, observed_dates)] -= matched
        extra = count - matched
        if extra > 0:
            if matching_expected:
                errors.append(
                    f"duplicate employment entry detected for {title_label(title)!r} "
                    f"with dates {date_label(observed_dates)!r}"
                )
            else:
                any_expected_title = any(key[0] == title for key in expected)
                if any_expected_title:
                    expected_dates = sorted(
                        date_label(key[1]) for key in expected if key[0] == title
                    )
                    too_many = count > expected_total_for_title(expected, title)
                    if too_many:
                        errors.append(
                            f"duplicate employment entry detected for {title_label(title)!r} "
                            f"with unexpected dates {date_label(observed_dates)!r}"
                        )
                    else:
                        errors.append(
                            f"duplicate or misdated employment entry detected for "
                            f"{title_label(title)!r} with unexpected employment dates "
                            f"{date_label(observed_dates)!r}; expected "
                            f"{', '.join(expected_dates)}"
                        )
                else:
                    errors.append(
                        f"unexpected employment entry with employment dates "
                        f"{date_label(observed_dates)!r} for role {title_label(title)!r}"
                    )
    for (title, dates), count in remaining.items():
        if count <= 0:
            continue
        if not _phrase_positions(compact, title, boundaries=True):
            errors.append(
                f"structured resume missing employment title: {title_label(title)}"
            )
        elif not _phrase_in(compact, dates):
            errors.append(
                f"structured resume missing employment dates: {date_label(dates)}"
            )
        else:
            errors.append(
                f"employment dates {date_label(dates)!r} are not associated with role "
                f"{title_label(title)!r}"
            )
    return errors, observed


def expected_total_for_title(expected: Counter, title: str) -> int:
    return sum(count for (expected_title, _dates), count in expected.items()
               if expected_title == title)


def _role_anchors(compact: str, roles: list[dict]) -> list[int | None]:
    anchors: list[int | None] = []
    cursor = 0
    for role in roles:
        fields = _role_composite_fields(role)
        matches = _field_permutation_matches(compact, fields) if fields else []
        candidate = next((start for start, _end in matches if start >= cursor), None)
        if candidate is None and matches:
            candidate = matches[0][0]
        if candidate is None and role.get("title"):
            title_positions = _phrase_positions(
                compact, role["title"], boundaries=True
            )
            candidate = next((start for start, _end in title_positions if start >= cursor),
                             title_positions[0][0] if title_positions else None)
        anchors.append(candidate)
        if candidate is not None:
            cursor = candidate + 1
    return anchors


def _role_segment(anchors: list[int | None], index: int, compact_length: int):
    start = anchors[index]
    if start is None:
        return None
    later = [position for position in anchors[index + 1:] if position is not None]
    end = min(later) if later else compact_length
    return start, end


def verify_structured_text(text: str, experience) -> list[str]:
    """Verify every structured employment/project hierarchy entry in extracted PDF text.

    Flat roles, roles with no projects, and roles whose projects were filtered out are all
    verified independently. Association checks cover title/employer/employment dates, role
    details, nested projects under the correct employer role, and project dates/details.
    """
    roles = experience_model.normalize_experience_records(experience)
    if not roles:
        return []
    compact = _normalise_dates_text(text)
    errors: list[str] = []
    heading_errors, _observed = _heading_observations(compact, roles)
    errors.extend(heading_errors)

    anchors = _role_anchors(compact, roles)
    global_project_signatures: Counter = Counter()
    expected_project_signatures: Counter = Counter()
    expected_flat_pairs: Counter = Counter()
    observed_flat_pairs: Counter = Counter()
    for role in roles:
        if (not role.get("dates") and role.get("title") and role.get("employer")):
            expected_flat_pairs[(
                _normalise_dates_text(role["title"]),
                _normalise_dates_text(role["employer"]),
            )] += 1

    for index, role in enumerate(roles):
        title = role.get("title", "")
        employer = role.get("employer", "")
        dates = role.get("dates", "")
        label = _role_label(role)
        if title and not _phrase_positions(compact, title, boundaries=True):
            message = f"structured resume missing employment title: {title}"
            if message not in errors:
                errors.append(message)
        if employer and not _phrase_positions(compact, employer, boundaries=True):
            message = f"structured resume missing employer: {employer}"
            if message not in errors:
                errors.append(message)
        if dates and not _phrase_positions(compact, dates, boundaries=True):
            message = f"structured resume missing employment dates: {dates}"
            if message not in errors:
                errors.append(message)

        if not dates and title and employer:
            observed_flat_pairs[(
                _normalise_dates_text(title),
                _normalise_dates_text(employer),
            )] += _ordered_pair_count(compact, title, employer)

        fields = _role_composite_fields(role)
        if len(fields) >= 2:
            if not _field_permutation_matches(compact, fields):
                present = all(
                    _phrase_positions(compact, field, boundaries=True) for field in fields
                )
                if present:
                    errors.append(
                        f"employment entry for {label} does not associate its title, "
                        "employer, and dates correctly"
                    )

        segment = _role_segment(anchors, index, len(compact))
        segment_text = compact[segment[0]:segment[1]] if segment else compact

        for detail in role.get("details", []):
            if not _phrase_in(compact, detail):
                message = f"structured resume missing role detail: {detail[:80]}"
                if message not in errors:
                    errors.append(message)
            elif segment and not _phrase_in(segment_text, detail):
                message = (
                    f"role detail {detail[:80]!r} is not associated with employment entry "
                    f"{label!r}"
                )
                if message not in errors:
                    errors.append(message)

        projects = role.get("projects", [])
        project_cursor = segment[0] if segment else 0
        for project in projects:
            name = project.get("name", "")
            project_dates = project.get("dates", "")
            project_dates_norm = _normalise_dates_text(project_dates)
            if name and not _phrase_positions(compact, name, boundaries=True):
                message = f"structured resume missing project: {name}"
                if message not in errors:
                    errors.append(message)
            elif segment and not _phrase_positions(segment_text, name, boundaries=True):
                message = (
                    f"project {name!r} is not associated with employment entry {label!r}"
                )
                if message not in errors:
                    errors.append(message)
            if project_dates and not _phrase_positions(
                    compact, project_dates_norm, boundaries=True):
                message = f"structured resume missing project dates: {project_dates}"
                if message not in errors:
                    errors.append(message)
            if name and project_dates_norm:
                signature = (
                    _normalise_dates_text(name),
                    project_dates_norm,
                )
                expected_project_signatures[signature] += 1
                association = _ordered_pair_count(compact, name, project_dates_norm)
                global_project_signatures[signature] += association
                if association == 0:
                    message = (
                        f"project dates {project_dates!r} are not associated with "
                        f"project {name!r}"
                    )
                    if message not in errors:
                        errors.append(message)

            project_block = compact
            if segment:
                # Strict association in the selected order: each project owns
                # the span from its heading (at/after the cursor) to the end
                # of the role segment. Callers pass the selected/prepared
                # roles, so tailoring order is checked, not assumed.
                block_start = project_cursor
                if name:
                    name_positions = [
                        start for start, _end in _phrase_positions(
                            compact, name, boundaries=True
                        )
                        if start >= project_cursor and start < segment[1]
                    ]
                    if name_positions:
                        block_start = name_positions[0]
                        project_cursor = block_start + 1
                project_block = compact[block_start:segment[1]]
            for detail in project.get("details", []):
                if not _phrase_in(compact, detail):
                    message = (
                        f"structured resume missing project detail for {name!r}: "
                        f"{detail[:80]}"
                    )
                    if message not in errors:
                        errors.append(message)
                elif segment and not _phrase_in(project_block, detail):
                    message = (
                        f"project detail for {name!r} is associated with the wrong "
                        "project or employment entry"
                    )
                    if message not in errors:
                        errors.append(message)

    for signature, expected_count in expected_project_signatures.items():
        observed_count = global_project_signatures.get(signature, 0)
        if observed_count > expected_count:
            errors.append(
                f"duplicate project detected: {signature[0]!r} with dates {signature[1]!r}"
            )
    for pair, expected_count in expected_flat_pairs.items():
        observed_count = observed_flat_pairs.get(pair, 0)
        if observed_count > expected_count:
            errors.append(
                f"duplicate employment entry detected for {pair[0]!r} at {pair[1]!r}"
            )
        elif observed_count == 0:
            errors.append(
                f"employment entry for {pair[0]!r} does not associate its title and employer "
                f"{pair[1]!r}"
            )
    return errors


# --------------------------------------------------------------------- HTML DOM checks
_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
    "param", "source", "track", "wbr",
}


class _HtmlNode:
    __slots__ = ("tag", "attrs", "children", "text_parts")

    def __init__(self, tag: str, attrs: dict | None = None):
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list[_HtmlNode] = []
        self.text_parts: list[str] = []

    @property
    def classes(self) -> set[str]:
        return set(str(self.attrs.get("class") or "").split())

    def text(self) -> str:
        pieces = list(self.text_parts)
        for child in self.children:
            pieces.append(child.text())
        return " ".join(piece for piece in pieces if piece)

    def normalised_text(self) -> str:
        return _normalise_text(self.text())


class _HtmlTreeParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _HtmlNode("document")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = _HtmlNode(tag, dict(attrs))
        self.stack[-1].children.append(node)
        if tag not in _VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        node = _HtmlNode(tag, dict(attrs))
        self.stack[-1].children.append(node)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        self.stack[-1].text_parts.append(data)


def _walk(node: _HtmlNode, *, skip_classes=None):
    skip_classes = skip_classes or set()
    for child in node.children:
        if child.classes & skip_classes:
            continue
        yield child
        yield from _walk(child, skip_classes=skip_classes)


def _nodes_by_class(node: _HtmlNode, class_name: str):
    return [item for item in _walk(node) if class_name in item.classes]


def _node_texts(nodes: list[_HtmlNode]) -> list[str]:
    return [node.normalised_text() for node in nodes]


def _bullets_outside_projects(job_node: _HtmlNode) -> tuple[list[str], list[str]]:
    project_details = []
    for sub in _nodes_by_class(job_node, "sub"):
        for li in _nodes_by_class(sub, "li"):
            project_details.append(li.normalised_text())
    all_lists = [
        item for item in _walk(job_node, skip_classes={"sub"})
        if item.tag == "ul" and "bullets" in item.classes
    ]
    role_details = []
    for bullet_list in all_lists:
        for li in _walk(bullet_list):
            if li.tag == "li":
                role_details.append(li.normalised_text())
    return role_details, project_details


def _html_project_name(project_node: _HtmlNode) -> str:
    names = _nodes_by_class(project_node, "proj-name")
    if names and names[0].normalised_text():
        return names[0].normalised_text()
    descs = _nodes_by_class(project_node, "proj-desc")
    if not descs:
        return ""
    text = descs[0].normalised_text()
    first_part = re.split(r"\s*[|–—]\s*|\s+-\s+", text, maxsplit=1)[0].strip()
    return first_part or text


def verify_structured_html(html_text: str, experience) -> list[str]:
    """Verify structured resume HTML/DOM before/alongside PDF text checks."""
    roles = experience_model.normalize_experience_records(experience)
    if not roles:
        return []
    parser = _HtmlTreeParser()
    try:
        parser.feed(str(html_text or ""))
        parser.close()
    except Exception as error:  # pragma: no cover - defensive against malformed HTML
        return [f"structured resume HTML could not be parsed: {error}"]
    root = parser.root
    errors: list[str] = []

    actual_jobs = _nodes_by_class(root, "job")
    expected_signatures = []
    for role in roles:
        expected_signatures.append((
            _normalise_text(role.get("title", "")),
            _normalise_text(role.get("dates", "")),
            _normalise_text(role.get("employer", "")),
        ))
    actual_by_signature: dict[tuple[str, str, str], list[int]] = {}
    actual_nodes = []
    for index, job in enumerate(actual_jobs):
        title_nodes = [item for item in _walk(job, skip_classes={"sub"})
                       if "job-title" in item.classes]
        meta_nodes = [item for item in _walk(job, skip_classes={"sub"})
                      if "job-meta" in item.classes]
        company_nodes = [item for item in _walk(job, skip_classes={"sub"})
                         if "job-company" in item.classes]
        signature = (
            title_nodes[0].normalised_text() if title_nodes else "",
            meta_nodes[0].normalised_text() if meta_nodes else "",
            company_nodes[0].normalised_text() if company_nodes else "",
        )
        actual_nodes.append((job, title_nodes, meta_nodes, company_nodes, signature))
        actual_by_signature.setdefault(signature, []).append(index)

    matched_indices: set[int] = set()
    expected_counter = Counter(expected_signatures)
    actual_counter = Counter(item[4] for item in actual_nodes)
    for signature, count in expected_counter.items():
        available = actual_counter.get(signature, 0)
        if available < count:
            role = next(
                role for role in roles
                if (
                    _normalise_text(role.get("title", "")),
                    _normalise_text(role.get("dates", "")),
                    _normalise_text(role.get("employer", "")),
                ) == signature
            )
            label = _role_label(role)
            same_title_other_dates = any(
                actual[4][0] == signature[0] and actual[4] != signature
                for actual in actual_nodes
            )
            if same_title_other_dates:
                errors.append(
                    f"employment dates {role.get('dates', '')!r} are not associated "
                    f"with employment entry {label!r} in structured HTML"
                )
            else:
                errors.append(
                    f"structured HTML missing employment entry for {label!r}"
                )
    for signature, count in actual_counter.items():
        extra = count - expected_counter.get(signature, 0)
        if extra <= 0:
            continue
        if any(signature[0] == expected[0] for expected in expected_counter):
            label = " / ".join(part for part in (signature[0], signature[2]) if part)
            message = f"duplicate employment entry detected for {label!r}"
            if signature[1]:
                message += f" with employment dates {signature[1]!r}"
            if message not in errors:
                errors.append(message)
        else:
            label = " / ".join(part for part in (signature[0], signature[2]) if part)
            errors.append(
                f"unexpected employment entry in structured HTML: {label or signature}"
            )

    for role in roles:
        signature = (
            _normalise_text(role.get("title", "")),
            _normalise_text(role.get("dates", "")),
            _normalise_text(role.get("employer", "")),
        )
        candidates = actual_by_signature.get(signature, [])
        matched = next((index for index in candidates if index not in matched_indices), None)
        if matched is None:
            continue
        matched_indices.add(matched)
        job, title_nodes, meta_nodes, company_nodes, _sig = actual_nodes[matched]
        label = _role_label(role)
        for field_label, expected_value, nodes in (
            ("title", role.get("title", ""), title_nodes),
            ("employment dates", role.get("dates", ""), meta_nodes),
            ("employer", role.get("employer", ""), company_nodes),
        ):
            wanted = _normalise_text(expected_value)
            actual_values = [node.normalised_text() for node in nodes]
            if wanted and (not actual_values or actual_values[0] != wanted):
                actual_text = actual_values[0] if actual_values else ""
                if actual_text and field_label == "employment dates":
                    errors.append(
                        f"wrong employment dates {actual_text!r} in structured HTML for "
                        f"{label!r}; expected {expected_value!r}"
                    )
                else:
                    errors.append(
                        f"structured HTML {field_label} mismatch for {label!r}: "
                        f"expected {expected_value!r}, got {actual_text!r}"
                    )
        if not role.get("title") and title_nodes:
            errors.append(f"unexpected title in structured HTML for {label!r}")
        if not role.get("dates") and meta_nodes:
            errors.append(f"unexpected employment dates in structured HTML for {label!r}")
        if not role.get("employer") and company_nodes:
            errors.append(f"unexpected employer in structured HTML for {label!r}")

        role_details, _project_details = _bullets_outside_projects(job)
        expected_details = [_normalise_text(item) for item in role.get("details", [])]
        expected_detail_counts = Counter(expected_details)
        actual_detail_counts = Counter(role_details)
        if actual_detail_counts != expected_detail_counts:
            for detail, count in expected_detail_counts.items():
                if actual_detail_counts.get(detail, 0) < count:
                    errors.append(
                        f"structured HTML missing role detail for {label!r}: {detail[:80]}"
                    )
            for detail, count in actual_detail_counts.items():
                if count > expected_detail_counts.get(detail, 0):
                    kind = ("duplicate" if detail in expected_detail_counts
                            else "wrong-association")
                    errors.append(
                        f"structured HTML has {kind} role detail for "
                        f"{label!r}: {detail[:80]}"
                    )

        sub_nodes = _nodes_by_class(job, "sub")
        expected_projects = role.get("projects", [])
        actual_project_signatures = []
        for sub in sub_nodes:
            sub_name_nodes = [item for item in _walk(sub)
                              if "sub-name" in item.classes]
            sub_meta_nodes = [item for item in _walk(sub)
                              if "sub-meta" in item.classes]
            sub_details = [item.normalised_text()
                           for item in _walk(sub) if item.tag == "li"]
            actual_project_signatures.append((
                sub_name_nodes[0].normalised_text() if sub_name_nodes else "",
                sub_meta_nodes[0].normalised_text() if sub_meta_nodes else "",
                tuple(sub_details),
            ))
        expected_project_signatures = [(
            _normalise_text(project.get("name", "")),
            _normalise_text(project.get("dates", "")),
            tuple(_normalise_text(detail) for detail in project.get("details", [])),
        ) for project in expected_projects]
        actual_project_counts = Counter(actual_project_signatures)
        expected_project_counts = Counter(expected_project_signatures)
        if actual_project_counts != expected_project_counts:
            for expected_project, expected_sig in zip(expected_projects,
                                                       expected_project_signatures):
                if (actual_project_counts.get(expected_sig, 0)
                        < expected_project_counts[expected_sig]):
                    errors.append(
                        f"structured HTML missing or wrong-association project "
                        f"{expected_project.get('name', '')!r} for {label!r}"
                    )
            for actual_sig, count in actual_project_counts.items():
                if count > expected_project_counts.get(actual_sig, 0):
                    errors.append(
                        f"structured HTML has duplicate or unexpected project "
                        f"{actual_sig[0]!r} under {label!r}"
                    )
        elif actual_project_signatures != expected_project_signatures:
            errors.append(
                f"structured HTML project order for {label!r} does not match "
                "the selected order"
            )

    # Key Projects must not duplicate nested projects rendered under employment.
    nested_names = set()
    for role in roles:
        for project in role.get("projects", []):
            name = experience_model.normalized_project_name(project.get("name", ""))
            if name:
                nested_names.add(name)
    for sub_name in _nodes_by_class(root, "sub-name"):
        name = experience_model.normalized_project_name(sub_name.text())
        if name:
            nested_names.add(name)
    key_projects = _nodes_by_class(root, "proj")
    seen_key_names: Counter = Counter()
    for node in key_projects:
        name = experience_model.normalized_project_name(_html_project_name(node))
        if not name:
            continue
        if name in nested_names:
            errors.append(
                f"duplicate project rendered in both Professional Experience and "
                f"Key Projects: {_html_project_name(node)}"
            )
        seen_key_names[name] += 1
        if seen_key_names[name] > 1:
            errors.append(
                f"duplicate project rendered multiple times in Key Projects: "
                f"{_html_project_name(node)}"
            )
    return errors


# --------------------------------------------------------------------- PDF/text entry points
def verify_text(text: str, expected_name: str, min_chars: int,
                structured_experience=None, structured_html=None) -> tuple[bool, list[str]]:
    errors = []
    if len(text.strip()) < min_chars:
        errors.append(f"fewer than {min_chars} extracted characters")
    if not expected_name.strip() or expected_name.casefold() not in text.casefold():
        errors.append("profile name missing")
    tokens = re.findall(r"\{\{[^}]+\}\}", text)
    if tokens:
        errors.append(f"unresolved template tokens: {', '.join(tokens[:5])}")
    if structured_experience is not None:
        errors.extend(verify_structured_text(text, structured_experience))
        if structured_html is not None:
            errors.extend(verify_structured_html(structured_html, structured_experience))
    return not errors, errors


def expected_name() -> str:
    if not PROFILE_PATH.is_file():
        raise ValueError(
            f"Profile not found at {PROFILE_PATH}; run onboarding (see "
            "agent/skills/onboarding/SKILL.md) to create my_profile/."
        )
    with PROFILE_PATH.open(encoding="utf-8-sig") as profile_file:
        profile = json.load(profile_file)
    identity = profile.get("identity", {}) if isinstance(profile, dict) else {}
    name = identity.get("legal_name") if isinstance(identity, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"Missing identity.legal_name in {PROFILE_PATH}")
    return name.strip()


def profile_experience():
    if not PROFILE_PATH.is_file():
        return []
    try:
        with PROFILE_PATH.open(encoding="utf-8-sig") as profile_file:
            profile = json.load(profile_file)
    except (OSError, ValueError):
        return []
    if not isinstance(profile, dict):
        return []
    return profile.get("experience", [])


def _load_structured_html(value):
    if value is None:
        return None
    if isinstance(value, Path):
        return value.read_text(encoding="utf-8-sig")
    text = str(value)
    if "<" in text:
        return text
    candidate = Path(text)
    if candidate.is_file():
        return candidate.read_text(encoding="utf-8-sig")
    return text


def verify_pdf(path: Path, name: str, min_chars: int,
               structured_experience=None, structured_html=None) -> tuple[bool, str]:
    reader = PdfReader(str(path))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    html_text = _load_structured_html(structured_html)
    valid, errors = verify_text(text, name, min_chars,
                                structured_experience=structured_experience,
                                structured_html=html_text)
    summary = f"{path.name}: pages={len(reader.pages)} chars={len(text.strip())}"
    if errors:
        return False, f"FAIL {summary}; {'; '.join(errors)}"
    return True, f"PASS {summary}; profile name present; no unresolved tokens"


def _selected_structured_experience(experience, job_folder: Path | None):
    roles = experience_model.normalize_experience_records(experience)
    if job_folder is None:
        prepared, _unknown = experience_model.prepare_roles_for_rendering(roles, [])
        return prepared
    config_path = job_folder / "tailoring.json"
    if not config_path.is_file():
        prepared, _unknown = experience_model.prepare_roles_for_rendering(roles, [])
        return prepared
    try:
        config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        prepared, _unknown = experience_model.prepare_roles_for_rendering(roles, [])
        return prepared
    if not isinstance(config, dict):
        prepared, _unknown = experience_model.prepare_roles_for_rendering(roles, [])
        return prepared
    explicit = config.get("experience_project_order")
    explicit_names = explicit if isinstance(explicit, list) else []
    jd_text = ""
    for jd_name in ("job_description.txt", "job-description.md"):
        jd_path = job_folder / jd_name
        if jd_path.is_file():
            try:
                jd_text = jd_path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                jd_text = ""
            break
    prepared, unknown = experience_model.prepare_roles_for_rendering(
        roles, explicit_names, jd_text
    )
    if unknown:
        raise ValueError(
            "unknown experience_project_order project(s): " + ", ".join(unknown)
        )
    return prepared


@cli_privacy.redact_io
def main(argv=None) -> int:
    parser = cli_privacy.RedactingArgumentParser(description=__doc__)
    parser.add_argument("resume_pdf", type=Path)
    parser.add_argument("cover_pdf", type=Path)
    parser.add_argument("--job-folder", type=Path, default=None,
                        help="optional job folder for tailoring selection-aware verification")
    parser.add_argument("--resume-html", type=Path, default=None,
                        help="optional rendered resume HTML for structured DOM verification")
    args = parser.parse_args(argv)

    try:
        name = expected_name()
        structured_experience = _selected_structured_experience(
            profile_experience(), args.job_folder
        )
        resume_html = None
        if args.resume_html is not None:
            resume_html = args.resume_html.read_text(encoding="utf-8-sig")
        checks = (
            verify_pdf(args.resume_pdf, name, 200,
                       structured_experience=structured_experience,
                       structured_html=resume_html),
            verify_pdf(args.cover_pdf, name, 100),
        )
    except (OSError, ValueError, KeyError, PdfReadError) as error:
        print(f"PDF verification could not run: {error}", file=sys.stderr)
        return 2

    for _, summary in checks:
        print(summary)
    return 0 if all(valid for valid, _ in checks) else 1


if __name__ == "__main__":
    sys.exit(cli_privacy.run_safely(main))
