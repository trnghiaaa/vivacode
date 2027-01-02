"""The CSV export of an assignment's vivas (S7; design section 5, CSV files).

What each row holds comes from services/reviews.py, so the file and the Vivas list
(L10) show the same numbers. This module only writes it down, for Excel.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.orm import Session

from vivacode.models import Appeal, User
from vivacode.services.courses import VIETNAM_TIME
from vivacode.services.reviews import ExportedViva, vivas_for_export

COLUMNS = (
    "student_id",
    "name",
    "email",
    "team",
    "attempt",
    "reset_type",
    "status",
    "started_at",
    "duration_minutes",
    "understanding",
    "reasoning",
    "ownership",
    "review_flags",
    "info_flags",
    "decision",
    "decided_by",
    "decided_at",
    "appeal",
)
# Where a spreadsheet could start a formula: at the start of a cell, and after a
# semicolon, tab or line break inside it. Excel splits on semicolons under regional
# settings that use a decimal comma, which would put the rest in a cell of its own.
_FORMULA = re.compile(r"""(^|[;\t\r\n])(?=[\s"]*[=+\-@])""")
# Numbers Excel would change: it drops leading zeros and keeps only 15 digits.
_CHANGED_BY_EXCEL = re.compile(r"0[0-9]+|[0-9]{16,}")


@dataclass(frozen=True)
class CsvFile:
    filename: str
    content: bytes


def export_vivas(session: Session, user: User, assignment_id: uuid.UUID) -> CsvFile:
    """GET /assignments/{id}/export.csv: one row per student per attempt."""
    assignment, rows = vivas_for_export(session, user, assignment_id)
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(COLUMNS)
    writer.writerows(_cells(row) for row in rows)
    return CsvFile(
        filename=_filename(assignment.title),
        # Excel reads Vietnamese names as UTF-8 only with a byte order mark.
        content=out.getvalue().encode("utf-8-sig"),
    )


def _cells(row: ExportedViva) -> tuple[str | int, ...]:
    viva, averages, decision = row.viva, row.averages, row.decision
    minutes = Decimal(row.duration_seconds) / 60 if row.duration_seconds is not None else None
    return (
        _student_number(row.student_number),
        _text(row.name),
        _text(row.email),
        _text(row.team),
        viva.attempt if viva is not None else 1,
        (viva.reset_type or "") if viva is not None else "",
        row.status,
        _time(viva.started_at if viva is not None else None),
        _one_decimal(minutes),
        _one_decimal(averages.understanding if averages is not None else None),
        _one_decimal(averages.reasoning if averages is not None else None),
        _one_decimal(averages.ownership if averages is not None else None),
        row.flags.review,
        row.flags.info,
        decision.outcome if decision is not None else "",
        _text(row.decided_by),
        _time(decision.decided_at if decision is not None else None),
        _appeal(row.appeal),
    )


def _appeal(appeal: Appeal | None) -> str:
    """Whether the student appealed (S19). The note itself stays in the app."""
    if appeal is None:
        return ""
    return "sent" if appeal.replied_at is None else "replied"


def _text(value: str | None) -> str:
    """Text people typed or imported, with an apostrophe before anything a spreadsheet
    would run as a formula."""
    return _FORMULA.sub(r"\1'", value or "")


def _student_number(value: str | None) -> str:
    if value and _CHANGED_BY_EXCEL.fullmatch(value):
        return f'="{value}"'  # digits only, so this can't hold anything but the number
    return _text(value)


def _one_decimal(value: Decimal | float | None) -> str:
    """Halves go up, as on L10: format() would write 2.25 as 2.2 where L10 shows 2.3."""
    if value is None:
        return ""
    return str(Decimal(value).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _time(value: datetime | None) -> str:
    """Vietnam time, year first, so Excel can't take the day for the month."""
    return value.astimezone(VIETNAM_TIME).strftime("%Y-%m-%d %H:%M") if value is not None else ""


def _filename(title: str) -> str:
    """The assignment's title in plain letters, digits and hyphens, and today's date."""
    # The letter đ has no accent to take off, so NFKD leaves it as it is.
    plain = unicodedata.normalize("NFKD", title.lower().replace("đ", "d"))
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    slug = re.sub(r"[^a-z0-9]+", "-", plain)[:60].strip("-") or "assignment"
    return f"{slug}-vivas-{datetime.now(VIETNAM_TIME):%Y-%m-%d}.csv"
