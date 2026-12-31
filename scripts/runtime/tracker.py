#!/usr/bin/env python
"""Query and update the Excel tracker without loading the workbook into the conversation.

    python scripts/runtime/tracker.py has-applied --company "Lucid Motors" --job-id 123
    python scripts/runtime/tracker.py init
    python scripts/runtime/tracker.py summary
    python scripts/runtime/tracker.py add --company X --title Y --status Applied --match 74
    python scripts/runtime/tracker.py update --company X --job-id 123 --status Interview \
        --note "Recruiter screen booked"

Output is one line of JSON. The workbook schema is fixed (see agent/skills/tracker/SKILL.md).
`summary` needs an existing workbook: when it is missing it prints an actionable message on
stderr and exits 3 without creating or touching anything.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

from _common import TRACKER_PATH, emit, norm, today
import cli_privacy  # noqa: E402

COLUMNS = (
    "Date Applied", "Company", "Job Title", "Job ID", "Job URL", "Location",
    "Posted Date", "Fit Score", "Portal/ATS", "Status", "Notes", "Match %",
)
STATUS_COLORS = {
    "Discovered": ("D9E2F3", "1F4E78", False),
    "Selected": ("8EA9DB", "FFFFFF", True),
    "Preparing Documents": ("E2EFDA", "375623", False),
    "Ready for Application": ("A9D08E", "375623", True),
    "Application In Progress": ("FCE4D6", "833C00", False),
    "Ready for Manual Submission": ("FFEB9C", "9C6500", False),
    "Manual Submission Required — CAPTCHA": ("FFC000", "7F6000", True),
    "Applied": ("C6EFCE", "006100", False),
    "Interview": ("BDD7EE", "1F4E78", False),
    "Offer": ("92D050", "FFFFFF", True),
    "Rejected": ("FFC7CE", "9C0006", False),
    "Skipped — Blocked": ("D9D9D9", "3F3F3F", False),
    "Failed": ("C00000", "FFFFFF", True),
    "Needs Review": ("FCE4EC", "880E4F", False),
    # Legacy names kept readable for existing workbooks/records.
    "Skipped": ("D9D9D9", "3F3F3F", False),
    "Manual Application Submission Needed": ("FFEB9C", "9C6500", False),
}

# Legacy status spellings canonicalize to their current equivalents for
# ranking/styling; stored cell values are left as recorded.
_STATUS_ALIASES = {
    "Manual Application Submission Needed": "Manual Submission Required — CAPTCHA",
    "Skipped": "Skipped — Blocked",
}

# Only genuine post-submission states count as Applied. Manual/blocked/failed/
# review states are recorded for visibility but never count as submitted.
_APPLIED_STATUSES = {"Applied", "Interview", "Offer", "Rejected"}

# Strength order for downgrade protection: a weaker pipeline status must never
# overwrite a stronger recorded outcome (e.g. Applied must not regress).
_STATUS_RANKS = {
    "Discovered": 5,
    "Selected": 10,
    "Preparing Documents": 20,
    "Needs Review": 25,
    "Ready for Application": 30,
    "Application In Progress": 35,
    "Ready for Manual Submission": 40,
    "Skipped — Blocked": 45,
    "Failed": 45,
    "Manual Submission Required — CAPTCHA": 50,
    "Rejected": 100,
    "Interview": 100,
    "Applied": 100,
    "Offer": 110,
}


def _canonical_status(status) -> str:
    text = str(status or "").strip()
    return _STATUS_ALIASES.get(text, text)


def _status_rank(status) -> int:
    canonical = _canonical_status(status)
    if not canonical:
        return -1
    # Unknown legacy/custom statuses rank above manual/blocked states so an
    # unrecognized stronger outcome is never silently downgraded.
    return _STATUS_RANKS.get(canonical, 55)


def _is_applied_status(status) -> bool:
    return _canonical_status(status) in _APPLIED_STATUSES
RESPONSES = ("Interview", "Offer", "Rejected")


def _workbook(path=TRACKER_PATH):
    import openpyxl
    return openpyxl.load_workbook(path)


def initialize(path=TRACKER_PATH) -> dict:
    """Create the empty, policy-compliant tracker without overwriting an existing workbook."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    path = Path(path)
    if path.exists():
        try:
            openpyxl.load_workbook(path, read_only=True).close()
        except Exception as error:
            return {"ok": False, "created": False,
                    "error": f"tracker exists but is unreadable; left untouched: {error}"}
        return {"ok": True, "created": False, "path": str(path)}

    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Applications"
    sheet.append(COLUMNS)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:L1"

    header_fill = PatternFill("solid", fgColor="1F4E78")
    for cell in sheet[1]:
        cell.fill = header_fill
        cell.font = Font(color="FFFFFF", bold=True)
        cell.alignment = Alignment(vertical="top", wrap_text=True)

    widths = (14, 26, 38, 22, 48, 28, 14, 12, 22, 38, 60, 12)
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[openpyxl.utils.get_column_letter(index)].width = width
    # NOTE: blank rows are intentionally not pre-styled here. Styling cells in
    # rows 2-1000 inflates max_row and pushes the first record to row 1001;
    # _first_empty_data_row() additionally ignores formatting-only cells.

    _sync_status_metadata(workbook)

    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", suffix=".xlsx", prefix=f".{path.stem}.",
            dir=path.parent, delete=False,
        ) as handle:
            temporary = Path(handle.name)
        workbook.save(temporary)
        if path.exists():
            return {"ok": True, "created": False, "path": str(path)}
        os.replace(temporary, path)
        return {"ok": True, "created": True, "path": str(path)}
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def _rows(workbook) -> list[dict]:
    sheet = workbook["Applications"]
    out = []
    for index, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
        if not row or not row[1]:
            continue
        out.append({"row": index, **{name: row[i] for i, name in enumerate(COLUMNS) if i < len(row)}})
    return out


def _as_date(value):
    if hasattr(value, "date"):
        return value.date()
    if isinstance(value, (int, float)):
        return date(1899, 12, 30) + timedelta(days=int(value))
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _matches(row: dict, company: str, job_id=None, url=None, title=None) -> bool:
    if norm(company) not in norm(row.get("Company")):
        return False
    if job_id and norm(job_id) != norm(row.get("Job ID")):
        return False
    if url and norm(url) != norm(row.get("Job URL")):
        return False
    if title and norm(title) != norm(row.get("Job Title")):
        return False
    return True


def _style(sheet, row_index: int, status: str) -> None:
    from openpyxl.styles import Font, PatternFill
    fill, font, bold = STATUS_COLORS.get(
        _canonical_status(status), STATUS_COLORS.get(status, ("FFFFFF", "000000", False)))
    cell = sheet.cell(row=row_index, column=COLUMNS.index("Status") + 1)
    cell.fill = PatternFill("solid", start_color=fill, end_color=fill)
    cell.font = Font(color=font, bold=bold)


def _sync_status_metadata(workbook) -> None:
    """Rebuild status dropdown + Legend from STATUS_COLORS (idempotent).

    Runs on every write (initialize/add/update) so existing workbooks gain new
    statuses in validation/legend without schema migration; records and the
    Applications sheet data are untouched.
    """
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    sheet = workbook["Applications"]
    sheet.data_validations.dataValidation = []
    validation = DataValidation(
        type="list", formula1='"' + ",".join(STATUS_COLORS) + '"', allow_blank=True
    )
    sheet.add_data_validation(validation)
    validation.add(f"J2:J{max(1000, sheet.max_row)}")

    if "Legend" in workbook.sheetnames:
        legend = workbook["Legend"]
        if legend.max_row >= 1:
            legend.delete_rows(1, legend.max_row)
    else:
        legend = workbook.create_sheet("Legend")
    header_fill = PatternFill("solid", fgColor="1F4E78")
    legend.append(("Status", "Fill", "Font", "Bold"))
    for cell in legend[1]:
        cell.fill = header_fill
        cell.font = Font(color="FFFFFF", bold=True)
    for status, (fill, font, bold) in STATUS_COLORS.items():
        legend.append((status, fill, font, bold))
        cell = legend.cell(row=legend.max_row, column=1)
        cell.fill = PatternFill("solid", fgColor=fill)
        cell.font = Font(color=font, bold=bold)
    for column, width in (("A", 42), ("B", 12), ("C", 12), ("D", 10)):
        legend.column_dimensions[column].width = width


def _first_empty_data_row(sheet) -> int:
    """First row >= 2 whose identity cells are all blank (formatting ignored)."""
    identity_indexes = tuple(COLUMNS.index(name) for name in ("Company", "Job Title", "Job ID"))
    for index, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
        values = [row[i] if i < len(row) else None for i in identity_indexes]
        if all(v is None or not str(v).strip() for v in values):
            return index
    return sheet.max_row + 1


def _find_existing_row(workbook, company: str, job_id=None, url=None, title=None):
    """Find a recorded row by stable identity: job ID, else URL, else title-only.

    Title is only a fallback when *both* sides lack job ID and URL — the same
    company+title with different requisitions must never merge.
    """
    rows = _rows(workbook)
    if job_id:
        for row in rows:
            if _matches(row, company, job_id=job_id):
                return row
    if url:
        for row in rows:
            if _matches(row, company, url=url):
                return row
    if title and not job_id and not url:
        for row in rows:
            if row.get("Job ID") or row.get("Job URL"):
                continue
            if _matches(row, company, title=title):
                return row
    return None


def _apply_row_update(sheet, row_index: int, *, status=None, match=None, note=None,
                      fill_fields=None) -> list:
    """Apply a guarded update to one tracker row; returns changed column names.

    Status only moves when the new status ranks >= the recorded one (no
    downgrades); notes append once (idempotent); blank fields may be filled.
    """
    changed = []
    status_col = COLUMNS.index("Status") + 1
    if status:
        existing_status = sheet.cell(row=row_index, column=status_col).value
        # Downgrade protection is absolute only for the genuine Applied family:
        # pipeline/blocker statuses may supersede each other freely within an
        # attempt lifecycle, but nothing weaker may overwrite Applied-family.
        protected = _is_applied_status(existing_status) and not _is_applied_status(status)
        if not protected and str(status) != str(existing_status or ""):
            sheet.cell(row=row_index, column=status_col, value=status)
            _style(sheet, row_index, status)
            changed.append("Status")
    if fill_fields:
        for column_name, value in fill_fields.items():
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            col = COLUMNS.index(column_name) + 1
            cell = sheet.cell(row=row_index, column=col)
            if cell.value is None or (isinstance(cell.value, str) and not cell.value.strip()):
                cell.value = value
                changed.append(column_name)
    if match is not None:
        col = COLUMNS.index("Match %") + 1
        cell = sheet.cell(row=row_index, column=col)
        if cell.value != match:
            cell.value = match
            changed.append("Match %")
    if note:
        col = COLUMNS.index("Notes") + 1
        cell = sheet.cell(row=row_index, column=col)
        existing_notes = (cell.value or "").strip() if isinstance(cell.value, str) else ""
        if str(note) not in existing_notes:
            cell.value = f"{existing_notes}\n{today()} {note}".strip()
            changed.append("Notes")
    return changed


def applications(path=TRACKER_PATH) -> list[dict]:
    """Read-only list of tracker application rows (never creates or modifies the workbook)."""
    return _rows(_workbook(path))


def has_applied(company: str, job_id=None, url=None, title=None, path=TRACKER_PATH) -> dict:
    """True only for genuine post-submission statuses (Applied/Interview/Offer/Rejected).

    A matching row in any other status (Manual Needed, CAPTCHA, Skipped,
    Failed, Needs Review, pipeline states…) is reported as recorded-but-not-
    applied so duplicate *recording* stays detectable without falsely
    counting the job as submitted.
    """
    for row in _rows(_workbook(path)):
        if _matches(row, company, job_id, url, title):
            status = row.get("Status") or ""
            return {"applied": _is_applied_status(status),
                    "recorded": True, "row": row["row"], "title": row.get("Job Title"),
                    "status": status, "date": str(row.get("Date Applied") or "")}
    return {"applied": False}


def _save_workbook(workbook, path) -> None:
    """Write the workbook atomically so concurrent reads never see a partial zip."""
    path = Path(path)
    handle, temporary = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.stem}.", suffix=".xlsx"
    )
    os.close(handle)
    try:
        workbook.save(temporary)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def add(company: str, title: str, path=TRACKER_PATH, **fields) -> dict:
    """Insert one tracker record, or update the existing row for the same job.

    Identity is matched by job ID, else application URL, else title (with
    company). Re-adding a recorded job updates that row in place — status
    transitions are rank-guarded (never downgraded), notes append once, and
    blank fields are filled — instead of creating a duplicate row.
    """
    workbook = _workbook(path)
    sheet = workbook["Applications"]
    requested_status = fields.get("status") or "Applied"
    existing = _find_existing_row(
        workbook, company, fields.get("job_id"), fields.get("url"), title)
    if existing is not None:
        row_index = existing["row"]
        changed = _apply_row_update(
            sheet, row_index, status=requested_status, match=fields.get("match"),
            note=fields.get("notes"),
            fill_fields={
                "Date Applied": fields.get("date") or today(),
                "Job URL": fields.get("url"),
                "Location": fields.get("location"),
                "Posted Date": fields.get("posted"),
                "Fit Score": fields.get("fit"),
                "Portal/ATS": fields.get("portal"),
                "Job ID": fields.get("job_id"),
            })
        _sync_status_metadata(workbook)
        _save_workbook(workbook, path)
        return {"ok": True, "row": row_index, "company": company, "title": title,
                "status": sheet.cell(row=row_index, column=COLUMNS.index("Status") + 1).value,
                "updated": True, "duplicate": True, "changed": changed}
    row_index = _first_empty_data_row(sheet)
    values = {
        "Date Applied": fields.get("date") or today(),
        "Company": company,
        "Job Title": title,
        "Job ID": fields.get("job_id"),
        "Job URL": fields.get("url"),
        "Location": fields.get("location"),
        "Posted Date": fields.get("posted"),
        "Fit Score": fields.get("fit"),
        "Portal/ATS": fields.get("portal"),
        "Status": requested_status,
        "Notes": fields.get("notes"),
        "Match %": fields.get("match"),
    }
    for index, name in enumerate(COLUMNS, start=1):
        sheet.cell(row=row_index, column=index, value=values[name])
    _style(sheet, row_index, values["Status"])
    _sync_status_metadata(workbook)
    _save_workbook(workbook, path)
    return {"ok": True, "row": row_index, "company": company, "title": title,
            "status": values["Status"], "updated": False}


def update(company: str, job_id=None, url=None, title=None, status=None, match=None,
           note=None, path=TRACKER_PATH) -> dict:
    """Guarded row update: status never downgrades; notes append once."""
    workbook = _workbook(path)
    sheet = workbook["Applications"]
    for row in _rows(workbook):
        if not _matches(row, company, job_id, url, title):
            continue
        changed = _apply_row_update(
            sheet, row["row"], status=status, match=match, note=note)
        _sync_status_metadata(workbook)
        _save_workbook(workbook, path)
        return {"ok": True, "row": row["row"], "changed": changed}
    return {"ok": False, "error": "no matching row"}


def summary(path=TRACKER_PATH) -> dict:
    rows = _rows(_workbook(path))
    counts: dict[str, int] = {}
    responses = []
    followups = []
    for row in rows:
        status = str(row.get("Status") or "").strip()
        counts[status or "blank"] = counts.get(status or "blank", 0) + 1
        applied = _as_date(row.get("Date Applied"))
        if status in RESPONSES:
            responses.append({"company": row.get("Company"), "status": status,
                              "date": str(applied or "")})
        if status == "Applied" and applied and applied + timedelta(days=7) <= date.today():
            followups.append({"company": row.get("Company"), "applied": str(applied)})
    return {"total": len(rows), "by_status": counts,
            "responses": sorted(responses, key=lambda r: r["date"], reverse=True)[:5],
            "followups_due": followups[:10]}


@cli_privacy.redact_io
def main(argv: list[str] | None = None) -> int:
    parser = cli_privacy.RedactingArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    initialize_command = sub.add_parser("init", help="create the empty tracker if missing")
    initialize_command.add_argument("--file", type=Path, default=TRACKER_PATH,
                                    help="tracker workbook path")

    check = sub.add_parser("has-applied", help="duplicate check")
    check.add_argument("--company", required=True)
    check.add_argument("--job-id")
    check.add_argument("--url")
    check.add_argument("--title")

    sub.add_parser("summary", help="status counts, recent responses, follow-ups due")

    create = sub.add_parser("add", help="append one application row")
    create.add_argument("--company", required=True)
    create.add_argument("--title", required=True)
    for flag in ("--job-id", "--url", "--location", "--posted", "--portal", "--fit",
                 "--status", "--notes", "--match", "--date"):
        create.add_argument(flag)

    edit = sub.add_parser("update", help="change status, match score, or notes")
    edit.add_argument("--company", required=True)
    for flag in ("--job-id", "--url", "--title", "--status", "--match", "--note"):
        edit.add_argument(flag)

    args = parser.parse_args(argv)
    if args.command == "init":
        result = initialize(args.file)
        emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "has-applied":
        emit(has_applied(args.company, args.job_id, args.url, args.title))
        return 0
    if args.command == "summary":
        path = TRACKER_PATH
        if not os.path.isfile(path):
            print(f"tracker: no workbook at {path}; run "
                  f"'python scripts/runtime/tracker.py init' to create an empty tracker "
                  f"(nothing was created and nothing was changed)", file=sys.stderr)
            return 3
        emit(summary(path))
        return 0
    if args.command == "add":
        emit(add(
            args.company, args.title, date=args.date, job_id=args.job_id, url=args.url,
            location=args.location, posted=args.posted, fit=args.fit, portal=args.portal,
            status=args.status, notes=args.notes, match=args.match,
        ))
        return 0
    if not any((args.status, args.match, args.note)):
        print("nothing to update: pass --status, --match, or --note", file=sys.stderr)
        return 2
    result = update(args.company, args.job_id, args.url, args.title, args.status,
                    args.match, args.note)
    emit(result)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(cli_privacy.run_safely(main))
