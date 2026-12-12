#!/usr/bin/env python
"""Query and update the Excel tracker without loading the workbook into the conversation.

    python scripts/runtime/tracker.py has-applied --company "Lucid Motors" --job-id 123
    python scripts/runtime/tracker.py init
    python scripts/runtime/tracker.py summary
    python scripts/runtime/tracker.py add --company X --title Y --status Applied --match 74
    python scripts/runtime/tracker.py update --company X --job-id 123 --status Interview \
        --note "Recruiter screen booked"

Output is one line of JSON. The workbook schema is fixed (see agent/skills/tracker/SKILL.md).
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

from _common import (DATA, TRACKER_PATH, emit, norm, replace_with_retry, today)

COLUMNS = (
    "Date Applied", "Company", "Job Title", "Job ID", "Job URL", "Location",
    "Posted Date", "Fit Score", "Portal/ATS", "Status", "Notes", "Match %",
)
STATUS_COLORS = {
    "Applied": ("C6EFCE", "006100", False),
    "Interview": ("BDD7EE", "1F4E78", False),
    "Offer": ("92D050", "FFFFFF", True),
    "Rejected": ("FFC7CE", "9C0006", False),
    "Failed": ("C00000", "FFFFFF", True),
    "Skipped": ("D9D9D9", "3F3F3F", False),
    "Ready for manual submission": ("FFF2CC", "7F6000", False),
    "Manual Application Submission Needed": ("FFEB9C", "9C6500", False),
}
RESPONSES = ("Interview", "Offer", "Rejected")
INTERVIEW_CLOSED = (
    "ended", "complete", "finished", "rejected", "declined", "withdrawn",
    "cancelled", "canceled", "not a fit", "no match",
)
INTERVIEW_LEAD_CUES = (
    "recruiter call", "phone screen", "availability", "may schedule",
    "scheduled", "booked", "interview invite", "interview request",
    "call request", "call from", "call confirmed", "reached out",
)
INTERVIEW_UNCONFIRMED_CUES = (
    "availability", "may schedule", "invite", "request", "to schedule", "awaiting",
)
INTERVIEW_CONFIRMED_CUES = ("scheduled", "booked", "confirmed", "reminder")
NOT_APPLIED_CUES = (
    "referr", "not applied", "no application", "outbound", "inbound",
    "unsolicited", "cold call",
)
SUBMITTED_STATUSES = ("applied", "submitted", "offer", "skipped", "rejected")
ATTENTION_CLOSED = (
    "rejected", "declined", "withdrawn", "cancelled", "canceled", "not a fit",
    "no match", "skipped", "failed", "not moving", "no response",
    "not interested", "closed", "ended",
)
POSITIVE_RESPONSE_CUES = ("interview", "offer") + INTERVIEW_LEAD_CUES
ACTION_RESPONSE_CUES = (
    "manual", "ready for", "follow", "needs", "action", "awaiting",
)
PENDING_RESPONSE_CUES = (
    "applied", "submitted", "review", "received", "ack", "screen", "in progress",
)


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
    for row in range(2, 1001):
        sheet.cell(row=row, column=COLUMNS.index("Notes") + 1).alignment = Alignment(
            wrap_text=True, vertical="top"
        )

    validation_values = ",".join(STATUS_COLORS)
    validation = DataValidation(
        type="list", formula1=f'"{validation_values}"', allow_blank=True
    )
    sheet.add_data_validation(validation)
    validation.add("J2:J1000")

    legend = workbook.create_sheet("Legend")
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
        replace_with_retry(temporary, path)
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


def _has_cue(text: str, cues) -> bool:
    lowered = text.lower()
    return any(cue in lowered for cue in cues)


def _lead_cue(text: str) -> str:
    lowered = text.lower()
    return next((cue for cue in INTERVIEW_LEAD_CUES if cue in lowered), "")


def _evidence(text: str, cue: str) -> str:
    for line in text.splitlines():
        if cue in line.lower():
            return line.strip()[:160]
    return cue


def _attention_reason(row: dict, applied) -> str:
    status = str(row.get("Status") or "").strip()
    text = f"{status}\n{row.get('Notes') or ''}"
    if _has_cue(text, ATTENTION_CLOSED):
        return "closed"
    if _has_cue(text, POSITIVE_RESPONSE_CUES):
        return "positive"
    if _has_cue(text, ACTION_RESPONSE_CUES):
        return "action"
    if _has_cue(text, PENDING_RESPONSE_CUES) or applied:
        return "pending"
    return "other"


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
    fill, font, bold = STATUS_COLORS.get(status, ("FFFFFF", "000000", False))
    cell = sheet.cell(row=row_index, column=COLUMNS.index("Status") + 1)
    cell.fill = PatternFill("solid", start_color=fill, end_color=fill)
    cell.font = Font(color=font, bold=bold)


def has_applied(company: str, job_id=None, url=None, title=None, path=TRACKER_PATH) -> dict:
    for row in _rows(_workbook(path)):
        if _matches(row, company, job_id, url, title):
            return {"applied": True, "row": row["row"], "title": row.get("Job Title"),
                    "status": row.get("Status"), "date": str(row.get("Date Applied") or "")}
    return {"applied": False}


def add(company: str, title: str, path=TRACKER_PATH, **fields) -> dict:
    workbook = _workbook(path)
    sheet = workbook["Applications"]
    row_index = sheet.max_row + 1
    values = {
        "Date Applied": fields.get("date") if fields.get("date") is not None else today(),
        "Company": company,
        "Job Title": title,
        "Job ID": fields.get("job_id"),
        "Job URL": fields.get("url"),
        "Location": fields.get("location"),
        "Posted Date": fields.get("posted"),
        "Fit Score": fields.get("fit"),
        "Portal/ATS": fields.get("portal"),
        "Status": fields.get("status") or "Applied",
        "Notes": fields.get("notes"),
        "Match %": fields.get("match"),
    }
    for index, name in enumerate(COLUMNS, start=1):
        sheet.cell(row=row_index, column=index, value=values[name])
    _style(sheet, row_index, values["Status"])
    workbook.save(path)
    return {"ok": True, "row": row_index, "company": company, "title": title,
            "status": values["Status"]}


def update(company: str, job_id=None, url=None, title=None, status=None, match=None,
           note=None, date=None, path=TRACKER_PATH) -> dict:
    workbook = _workbook(path)
    sheet = workbook["Applications"]
    changed = []
    for row in _rows(workbook):
        if not _matches(row, company, job_id, url, title):
            continue
        if status:
            sheet.cell(row=row["row"], column=COLUMNS.index("Status") + 1, value=status)
            _style(sheet, row["row"], status)
            changed.append("Status")
        if date is not None:
            sheet.cell(row=row["row"], column=COLUMNS.index("Date Applied") + 1, value=date)
            changed.append("Date Applied")
        if match is not None:
            sheet.cell(row=row["row"], column=COLUMNS.index("Match %") + 1, value=match)
            changed.append("Match %")
        if note:
            cell = sheet.cell(row=row["row"], column=COLUMNS.index("Notes") + 1)
            existing = (cell.value or "").strip()
            cell.value = f"{existing}\n{today()} {note}".strip()
            changed.append("Notes")
        workbook.save(path)
        return {"ok": True, "row": row["row"], "changed": changed}
    return {"ok": False, "error": "no matching row"}


def summary(path=TRACKER_PATH) -> dict:
    rows = _rows(_workbook(path))
    counts: dict[str, int] = {}
    responses = []
    followups = []
    interviews_active = []
    interviews_pending = []
    job_status = []
    for row in rows:
        status = str(row.get("Status") or "").strip()
        notes = str(row.get("Notes") or "").strip()
        counts[status or "blank"] = counts.get(status or "blank", 0) + 1
        applied = _as_date(row.get("Date Applied"))
        if status in RESPONSES:
            responses.append({"company": row.get("Company"), "status": status,
                              "date": str(applied or "")})
        if status == "Applied" and applied and applied + timedelta(days=7) <= date.today():
            followups.append({"company": row.get("Company"), "applied": str(applied)})

        status_lower = status.lower()
        text = f"{status}\n{notes}"
        closed = _has_cue(text, INTERVIEW_CLOSED)
        confirmed = _has_cue(status_lower, INTERVIEW_CONFIRMED_CUES)
        unconfirmed = _has_cue(status_lower, INTERVIEW_UNCONFIRMED_CUES)
        active = (
            "interview" in status_lower and not closed
            and not (unconfirmed and not confirmed)
        )
        if active:
            interviews_active.append({
                "company": row.get("Company"),
                "title": row.get("Job Title"),
                "status": status,
                "date": str(applied or ""),
                "notes": notes[:160],
            })

        cue = _lead_cue(text)
        if cue and not active and not _has_cue(text, ATTENTION_CLOSED):
            applied_flag = (
                bool(applied) or _has_cue(status_lower, SUBMITTED_STATUSES)
                or "application received" in status_lower
            )
            not_applied = not applied_flag or _has_cue(text, NOT_APPLIED_CUES)
            interviews_pending.append({
                "company": row.get("Company"),
                "title": row.get("Job Title"),
                "status": status or "Recruiter lead",
                "date": str(applied or ""),
                "evidence": _evidence(text, cue),
                "applied": applied_flag,
                "not_applied": not_applied,
            })

        job_status.append({
            "company": row.get("Company"),
            "title": row.get("Job Title"),
            "job_id": str(row.get("Job ID") or ""),
            "status": status,
            "date": str(applied or ""),
            "score": row.get("Match %") or row.get("Fit Score") or 0,
            "reason": _attention_reason(row, applied),
            "url": str(row.get("Job URL") or ""),
            "applied_by": _applied_by(row),
            "notes": notes[:200],
        })

    applied_jobs = [
        row for row in job_status
        if row["applied_by"] in {"agent", "manual"}
        and row["status"].lower() not in {"skipped", "ready for manual submission"}
    ]
    return {"total": len(rows), "by_status": counts,
            "responses": sorted(responses, key=lambda r: r["date"], reverse=True)[:5],
            "followups_due": followups[:10],
            "interviews_active": sorted(
                interviews_active, key=lambda r: r["date"], reverse=True
            )[:10],
            "interviews_pending": sorted(
                interviews_pending, key=lambda r: (r["not_applied"], r["date"]),
                reverse=True,
            )[:10],
            "applied_jobs": sorted(applied_jobs, key=lambda r: r["date"], reverse=True)[:100],
            "job_status": job_status[:200]}


PREPARED_STATUSES = {
    "Ready for manual submission", "Manual Application Submission Needed",
}
NOTE_STATUS_CUES = (
    "update on your application at", "thank you from", "referred by",
    "application itself was not previously logged",
)
SUBMITTED_PREFIXES = ("applied", "interview", "offer", "rejected", "failed")


def is_application_row(row: dict) -> bool:
    """Distinguish application records from long mail-note text in the Status cell."""
    status = str(row.get("Status") or "").strip()
    if not status or len(status) > 120:
        return False
    lowered = status.lower()
    if any(cue in lowered for cue in NOTE_STATUS_CUES):
        return False
    if status in STATUS_COLORS:
        return True
    return lowered.startswith(SUBMITTED_PREFIXES)


def _applied_by(row: dict) -> str:
    """Attribute an application to Agent or Manual.

    Covers the current note text ("Applied by Agent") and the legacy statuses
    "Applied - agent" / "Applied - manual" written before notes were recorded.
    """
    text = f"{row.get('Status') or ''}\n{row.get('Notes') or ''}".lower()
    if "applied by agent" in text or "agent apply" in text or "applied - agent" in text:
        return "agent"
    if ("applied manually" in text or "applied by manual" in text
            or "applied - manual" in text):
        return "manual"
    return ""


def metrics(path=TRACKER_PATH, applications_dir=None) -> dict:
    """Canonical dashboard counts; never derive them from raw workbook rows."""
    rows = _rows(_workbook(path))
    applications = [row for row in rows if is_application_row(row)]
    prepared_tracker = sum(
        1 for row in applications
        if str(row.get("Status") or "").strip() in PREPARED_STATUSES
    )
    folder = Path(applications_dir) if applications_dir is not None else DATA / "applications" / "current"
    prepared_folders = 0
    if folder.is_dir():
        for job in (item for item in folder.iterdir() if item.is_dir()):
            has_jd = (job / "Job.md").exists() or (job / "job-description.md").exists()
            if has_jd and list(job.glob("*_Resume.pdf")) and list(job.glob("*_CoverLetter.pdf")):
                prepared_folders += 1

    applied_rows = [
        row for row in applications
        if str(row.get("Status") or "").strip() not in PREPARED_STATUSES
        and str(row.get("Status") or "").strip().lower() != "skipped"
    ]
    applied = len(applied_rows)
    agent_applied = sum(1 for row in applied_rows if _applied_by(row) == "agent")
    manual_applied = sum(1 for row in applied_rows if _applied_by(row) == "manual")
    active = sum(
        1 for row in applied_rows
        if not _has_cue(f"{row.get('Status') or ''}\n{row.get('Notes') or ''}",
                        ATTENTION_CLOSED)
    )
    summary_rows = summary(path).get("interviews_active") or []
    offers = sum(
        1 for row in applications
        if str(row.get("Status") or "").strip().lower() == "offer"
    )
    skipped = sum(
        1 for row in applications
        if str(row.get("Status") or "").strip().lower() == "skipped"
    )
    return {
        "ok": True,
        "prepared": max(prepared_tracker, prepared_folders),
        "ready": prepared_folders,
        "applied": applied,
        "agent_applied": agent_applied,
        "manual_applied": manual_applied,
        "unattributed_applied": applied - agent_applied - manual_applied,
        "active": active,
        "interviews": len(summary_rows),
        "offers": offers,
        "skipped": skipped,
        "raw_total": len(rows),
        "valid_records": len(applications),
        "excluded_note_rows": len(rows) - len(applications),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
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
    sub.add_parser("metrics", help="canonical dashboard counts from valid application records")

    create = sub.add_parser("add", help="append one application row")
    create.add_argument("--company", required=True)
    create.add_argument("--title", required=True)
    for flag in ("--job-id", "--url", "--location", "--posted", "--portal", "--fit",
                 "--status", "--notes", "--match", "--date"):
        create.add_argument(flag)

    edit = sub.add_parser("update", help="change status, match score, or notes")
    edit.add_argument("--company", required=True)
    for flag in ("--job-id", "--url", "--title", "--status", "--match", "--note", "--date"):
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
        emit(summary())
        return 0
    if args.command == "metrics":
        emit(metrics())
        return 0
    if args.command == "add":
        emit(add(
            args.company, args.title, date=args.date, job_id=args.job_id, url=args.url,
            location=args.location, posted=args.posted, fit=args.fit, portal=args.portal,
            status=args.status, notes=args.notes, match=args.match,
        ))
        return 0
    if not any((args.status, args.match, args.note, args.date)):
        print("nothing to update: pass --status, --match, --note, or --date", file=sys.stderr)
        return 2
    result = update(args.company, args.job_id, args.url, args.title, args.status,
                    args.match, args.note, args.date)
    emit(result)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
