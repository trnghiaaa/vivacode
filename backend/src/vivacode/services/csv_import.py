"""Import students and teams from a CSV file (M2, L3, L5; design section 5, "CSV files").

Both imports read the file, check every row, and then either answer with the
rows (dry run) or save them in one transaction. The rules for one person are
the ones adding or moving that person by hand follows: `enrol_student()` in
services/courses.py, and `place_member()` and `transfer_member()` in
services/teams.py.
"""

import csv
import io
import unicodedata
import uuid
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from itertools import batched
from typing import Literal

from fastapi import UploadFile
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.models import Assignment, Course, CourseMember, Repository, Team, TeamMember, User
from vivacode.schemas.assignments import AddTeamRequest
from vivacode.schemas.courses import (
    AddMemberRequest,
    StudentImportPreview,
    StudentImportResult,
    StudentImportRow,
)
from vivacode.schemas.teams import TeamImportPreview, TeamImportResult, TeamImportRow
from vivacode.services.assignments import get_assignment, team_name_key
from vivacode.services.courses import enrol_student, get_course, student_account_problem
from vivacode.services.passwords import normalize_email
from vivacode.services.teams import (
    MOVE_AFTER_QUESTIONS,
    MOVE_DURING_IMPORT,
    place_member,
    recompute_analysed_team_repo,
    students_fixed_in_team,
    teams_being_imported,
    transfer_member,
)

MAX_CSV_BYTES = 1024 * 1024
STUDENT_COLUMNS = ("name", "student_id", "email")
TEAM_COLUMNS = ("team", "email")

# Emails looked up per query, well under Postgres's limit on parameters.
_LOOKUP_BATCH = 1000
_MISSING = "Missing."


# The file ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Line:
    """One row under the header: its line in the file, its cells by column, and
    the problem when its cells don't line up with the header."""

    number: int
    cells: dict[str, str]
    problem: str | None


def _file_error(message: str) -> AppError:
    """A problem with the whole file: the pages show `fields.file` on the file field."""
    return AppError("validation_error", message, fields={"file": message})


def _listed(names: Iterable[str]) -> str:
    *rest, last = names
    return f"{', '.join(rest)} and {last}" if rest else last


def _read_text(upload: UploadFile) -> str:
    raw = upload.file.read(MAX_CSV_BYTES + 1)
    if len(raw) > MAX_CSV_BYTES:
        raise AppError("file_too_large", "CSV files must be 1 MB or smaller.")
    try:
        # utf-8-sig drops the byte order mark Excel puts first.
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise _file_error(
            'This file is not UTF-8. In Excel, save it as "CSV UTF-8 (Comma delimited)".'
        ) from exc
    if "\x00" in text:
        raise _file_error("This is not a CSV file.")
    if not text.strip():
        raise _file_error("The file is empty.")
    # An accented letter can be stored as one character or two (letter plus accent):
    # use one form, so the same Vietnamese team name always matches.
    return unicodedata.normalize("NFC", text)


def _rows(text: str) -> Iterator[tuple[int, list[str]]]:
    """Each row that isn't blank, with the line it starts on and its cells trimmed."""
    first = next(line for line in text.splitlines() if line.strip())
    # Excel separates with semicolons where the comma is the decimal sign, as in Vietnam.
    delimiter = ";" if ";" in first and "," not in first else ","
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    while True:
        line = reader.line_num + 1
        try:
            cells = next(reader, None)
        except csv.Error as exc:
            raise _file_error(f"Line {line} can't be read. Check its quotation marks.") from exc
        if cells is None:
            return
        cells = [cell.strip() for cell in cells]
        if any(cells):
            yield line, cells


def _read_csv(upload: UploadFile, columns: tuple[str, ...]) -> list[_Line]:
    """The rows of a CSV file with these columns, in any order. Other columns are ignored."""
    rows = _rows(_read_text(upload))
    _, header_cells = next(rows, (1, []))
    header = [cell.lower() for cell in header_cells]
    missing = [column for column in columns if column not in header]
    if missing:
        raise _file_error(
            f"The first row must name the columns {_listed(columns)}. Missing: {_listed(missing)}."
        )
    for column in columns:
        if header.count(column) > 1:
            raise _file_error(f"The first row has the column {column} more than once.")
    position = {column: header.index(column) for column in columns}
    return [
        _Line(
            number=number,
            cells={c: cells[i] if i < len(cells) else "" for c, i in position.items()},
            problem=(
                "This row has more cells than the first row. Put quotation marks around a "
                "value that contains the separator."
                if any(cells[len(header) :])
                else None
            ),
        )
        for number, cells in rows
    ]


def _problems(exc: ValidationError) -> dict[str, str]:
    """What is wrong with each field, in words for the preview."""
    problems: dict[str, str] = {}
    for error in exc.errors():
        context = error.get("ctx", {})
        if error["type"] == "string_too_short":
            message = _MISSING
        elif error["type"] == "string_too_long":
            message = f"Use at most {context['max_length']} characters."
        else:
            message = str(context.get("error", error["msg"]))
        problems.setdefault(str(error["loc"][0]), message)
    return problems


def _email_repeated(first_lines: dict[str, int], email: str, line: int) -> str | None:
    """The problem when an earlier row has this email. The first row keeps it."""
    first = first_lines.setdefault(email, line)
    return None if first == line else f"This email is already on line {first}."


def _refuse_bad_rows(bad_lines: list[int]) -> None:
    """Without skip_invalid, one bad row means nothing is saved."""
    if not bad_lines:
        return
    count = len(bad_lines)
    found = (
        f"Line {bad_lines[0]} has a problem"
        if count == 1
        else f"{count} rows have problems, the first on line {bad_lines[0]}"
    )
    raise _file_error(f"{found}, so nothing was imported. Check the file again to see why.")


# Students ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _StudentPlan:
    """A checked row, with what saving it needs. `payload` is None when a cell is invalid."""

    row: StudentImportRow
    payload: AddMemberRequest | None
    account: User | None
    member: CourseMember | None


def _name_can_change(account: User) -> bool:
    """Until a student sets a password, the name is the lecturers' to correct.
    From then on it is the one they entered themselves, shown in all their courses."""
    return account.password_hash is None


def _accounts_by_email(session: Session, emails: Iterable[str]) -> dict[str, User]:
    return {
        account.email: account
        for batch in batched(emails, _LOOKUP_BATCH)
        for account in session.scalars(select(User).where(User.email.in_(batch)))
    }


def _plan_students(session: Session, course: Course, lines: list[_Line]) -> list[_StudentPlan]:
    emails = [normalize_email(line.cells["email"]) for line in lines]
    accounts = _accounts_by_email(session, dict.fromkeys(emails))
    members = {
        member.user_id: member
        for member in session.scalars(
            select(CourseMember).where(CourseMember.course_id == course.id)
        )
    }

    plans: list[_StudentPlan] = []
    first_lines: dict[str, int] = {}
    for line, email in zip(lines, emails, strict=True):
        payload: AddMemberRequest | None = None
        errors: dict[str, str] = {}
        try:
            payload = AddMemberRequest.model_validate(line.cells)
        except ValidationError as exc:
            errors = _problems(exc)
        if line.problem is not None:
            errors["name"] = line.problem
        account = accounts.get(email)
        if not email:
            errors["email"] = _MISSING
        elif "email" not in errors:
            problem = student_account_problem(account) or _email_repeated(
                first_lines, email, line.number
            )
            if problem is not None:
                errors["email"] = problem
        member = members.get(account.id) if account is not None else None
        keeps_name = (
            account is not None
            and "email" not in errors
            and not _name_can_change(account)
            and account.display_name != line.cells["name"]
        )
        plans.append(
            _StudentPlan(
                row=StudentImportRow(
                    line=line.number,
                    name=line.cells["name"],
                    student_id=line.cells["student_id"],
                    email=email,
                    action="update" if member is not None else "add",
                    kept_name=account.display_name if account is not None and keeps_name else None,
                    errors=errors,  # type: ignore[arg-type]
                ),
                payload=payload,
                account=account,
                member=member,
            )
        )
    return plans


def import_students(
    session: Session,
    user: User,
    course_id: uuid.UUID,
    upload: UploadFile,
    *,
    dry_run: bool,
    skip_invalid: bool,
) -> StudentImportPreview | StudentImportResult:
    """Add the file's students to the course; an email already in the course
    updates that student's ID. The name follows the file only until the student
    has joined. No invites are sent."""
    course, _ = get_course(session, user, course_id, "write")
    lines = _read_csv(upload, STUDENT_COLUMNS)
    if not dry_run:
        # One import of a course at a time: a double click must not add students twice.
        session.execute(select(Course.id).where(Course.id == course.id).with_for_update())
    plans = _plan_students(session, course, lines)
    if dry_run:
        return StudentImportPreview(rows=[plan.row for plan in plans])

    bad_lines = [plan.row.line for plan in plans if plan.row.errors]
    if not skip_invalid:
        _refuse_bad_rows(bad_lines)

    added = updated = 0
    for plan in plans:
        if plan.row.errors or plan.payload is None:
            continue
        if plan.account is not None and _name_can_change(plan.account):
            plan.account.display_name = plan.payload.name
        if plan.member is not None:
            plan.member.student_number = plan.payload.student_id
            updated += 1
        else:
            enrol_student(session, course, plan.account, plan.payload)
            added += 1
    session.commit()
    return StudentImportResult(added=added, updated=updated, skipped=len(bad_lines))


# Teams ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _TeamPlan:
    """A checked row, with the student it places and the team they are in now."""

    row: TeamImportRow
    user_id: uuid.UUID | None
    member: TeamMember | None


def _plan_teams(
    session: Session,
    assignment: Assignment,
    lines: list[_Line],
    teams: dict[str, Team],
) -> list[_TeamPlan]:
    """Check every row against the course's students and the assignment's teams.

    `teams` is keyed by `team_name_key()`, so "team 9" in the file is the team
    "Team 9". Each row shows the team's own name, or for a new team the first
    spelling in the file, which is the one it is created with.
    """
    students = {
        email: (user_id, name)
        for user_id, email, name in session.execute(
            select(User.id, User.email, User.display_name)
            .join(CourseMember, CourseMember.user_id == User.id)
            .where(
                CourseMember.course_id == assignment.course_id,
                CourseMember.role == "student",
            )
        )
    }
    members = {
        member.user_id: member
        for member in session.scalars(
            select(TeamMember).where(TeamMember.assignment_id == assignment.id)
        )
    }
    teams_by_id = {team.id: team for team in teams.values()}

    plans: list[_TeamPlan] = []
    first_lines: dict[str, int] = {}
    new_spellings: dict[str, str] = {}
    for line in lines:
        name = line.cells["team"]
        key = team_name_key(name)
        email = normalize_email(line.cells["email"])
        errors: dict[str, str] = {}
        try:
            AddTeamRequest(name=name)
        except ValidationError as exc:
            errors["team"] = _problems(exc)["name"]
        new_team = "team" not in errors and key not in teams
        if key in teams:
            name = teams[key].name
        elif new_team:
            name = new_spellings.setdefault(key, name)
        if line.problem is not None:
            errors["team"] = line.problem

        user_id, student_name = students.get(email, (None, None))
        if not email:
            errors["email"] = _MISSING
        elif user_id is None:
            errors["email"] = "No student in this course has this email."
        else:
            repeated = _email_repeated(first_lines, email, line.number)
            if repeated is not None:
                errors["email"] = repeated

        member = members.get(user_id) if user_id is not None else None
        current = teams_by_id[member.team_id] if member is not None else None
        action: Literal["add", "move", "none"] = "add"
        if current is not None:
            action = "none" if current is teams.get(key) else "move"
        plans.append(
            _TeamPlan(
                row=TeamImportRow(
                    line=line.number,
                    team=name,
                    email=email,
                    student_name=student_name,
                    action=action,
                    new_team=new_team,
                    from_team=current.name if current is not None and action == "move" else None,
                    errors=errors,  # type: ignore[arg-type]
                ),
                user_id=user_id,
                member=member,
            )
        )
    _refuse_moves(session, assignment, teams, plans)
    return plans


def _refuse_moves(
    session: Session,
    assignment: Assignment,
    teams: dict[str, Team],
    plans: list[_TeamPlan],
) -> None:
    """Put the reasons a single move is refused (M2) on the rows that move a student."""
    moving = [
        (plan.row, plan.member)
        for plan in plans
        if plan.row.action == "move" and plan.member is not None and not plan.row.errors
    ]
    if not moving:
        return
    importing = teams_being_imported(session, [team.id for team in teams.values()])
    fixed = students_fixed_in_team(session, assignment.id, [member.user_id for _, member in moving])
    for row, member in moving:
        target = teams.get(team_name_key(row.team))
        if member.team_id in importing or (target is not None and target.id in importing):
            row.errors["team"] = MOVE_DURING_IMPORT
        elif member.user_id in fixed:
            row.errors["team"] = MOVE_AFTER_QUESTIONS


def import_teams(
    session: Session,
    user: User,
    assignment_id: uuid.UUID,
    upload: UploadFile,
    settings: Settings,
    *,
    dry_run: bool,
    skip_invalid: bool,
) -> TeamImportPreview | TeamImportResult:
    """Put the file's students in their teams, creating the teams that don't
    exist. A student in another team moves, with their Git emails; a student
    already in the team named stays as they are."""
    # One import of an assignment at a time.
    assignment, course, _ = get_assignment(
        session, user, assignment_id, "write", for_update=not dry_run
    )
    lines = _read_csv(upload, TEAM_COLUMNS)
    repos: dict[uuid.UUID, Repository] = {}
    if not dry_run:
        # No repository import or single move halfway through: they lock the same rows.
        repos = {
            repo.team_id: repo
            for repo in session.scalars(
                select(Repository)
                .join(Team, Team.id == Repository.team_id)
                .where(Team.assignment_id == assignment.id)
                .order_by(Repository.id.asc())
                .with_for_update(of=Repository)
            )
        }
    teams: dict[str, Team] = {}
    for team in session.scalars(
        select(Team)
        .where(Team.assignment_id == assignment.id)
        .order_by(Team.created_at.asc(), Team.id.asc())
    ):
        # Teams added before names were compared ignoring case can share a key: the oldest wins.
        teams.setdefault(team_name_key(team.name), team)
    plans = _plan_teams(session, assignment, lines, teams)
    if dry_run:
        return TeamImportPreview(rows=[plan.row for plan in plans])

    bad_lines = [plan.row.line for plan in plans if plan.row.errors]
    if not skip_invalid:
        _refuse_bad_rows(bad_lines)
    ready = [plan for plan in plans if not plan.row.errors]

    # Every row of a new team shows the same spelling, the one it is created with.
    new_names = {team_name_key(plan.row.team): plan.row.team for plan in ready if plan.row.new_team}
    for key, name in new_names.items():
        teams[key] = Team(assignment_id=assignment.id, name=name)
        session.add(teams[key])
    session.flush()

    placed = 0
    changed_teams: set[uuid.UUID] = set()
    for plan in ready:
        if plan.row.action == "none":
            continue
        target = teams[team_name_key(plan.row.team)]
        if plan.member is None:
            assert plan.user_id is not None  # a row with no student has an error
            place_member(session, target, plan.user_id)
        else:
            changed_teams |= {plan.member.team_id, target.id}
            transfer_member(
                session,
                course_id=course.id,
                actor_id=user.id,
                member=plan.member,
                target=target,
            )
        placed += 1
    session.flush()
    for team_id, repo in repos.items():
        if team_id in changed_teams:
            recompute_analysed_team_repo(session, repo, settings=settings)
    session.commit()
    return TeamImportResult(
        teams_created=len(new_names), students_placed=placed, skipped=len(bad_lines)
    )
