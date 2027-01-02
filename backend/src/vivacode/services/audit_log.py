"""Reading the audit log (L4, M18). Rows are written with vivacode.audit.write_audit().

A row holds IDs and short labels, so this module turns them into names when the log is
read. It shows today's names, and still gives a line when a record is gone: the privacy
deletes remove questions, vivas and scores but keep the log. Only IDs, names and labels
are read, never question text, transcripts, code, staff notes or appeals.
"""

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import ColumnElement, func, select, tuple_
from sqlalchemy.orm import Session

from vivacode.models import (
    Accommodation,
    Assignment,
    AuditLog,
    Flag,
    GitAlias,
    Question,
    Team,
    TeamMember,
    Turn,
    User,
    VivaSession,
)
from vivacode.schemas.audit import AuditEntry, AuditLogPage, AuditPerson, AuditType
from vivacode.services.courses import get_course
from vivacode.services.reviews import FLAG_TITLES

# Written by a scheduled task (tasks/tick.py), not by a person.
_AUTOMATIC_ACTIONS = frozenset({"retention_delete"})


def list_audit_log(
    session: Session,
    user: User,
    course_id: uuid.UUID,
    *,
    page: int,
    page_size: int,
    actor: uuid.UUID | None = None,
    audit_type: AuditType | None = None,
) -> AuditLogPage:
    """GET /courses/{id}/audit-log. Owner and co-owners: tutors can't see it (M1)."""
    course, _ = get_course(session, user, course_id, "write")
    shown = [AuditLog.course_id == course.id, _shown()]
    where = [*shown]
    if actor is not None:
        where.append(AuditLog.actor_id == actor)
    if audit_type is not None:
        where.append(_is_type(audit_type))

    total = session.scalar(select(func.count()).select_from(AuditLog).where(*where)) or 0
    rows = list(
        session.scalars(
            select(AuditLog)
            .where(*where)
            # Rows saved together can share a time, so the id settles their order.
            .order_by(AuditLog.at.desc(), AuditLog.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    people = session.execute(
        select(User.id, User.display_name)
        .where(User.id.in_(select(AuditLog.actor_id).where(*shown)))
        .order_by(User.display_name, User.id)
    ).all()
    actors = {person.id: AuditPerson(id=person.id, display_name=person[1]) for person in people}
    names = _load_names(session, rows)
    return AuditLogPage(
        items=[
            AuditEntry(
                id=row.id,
                at=row.at,
                actor=actors.get(row.actor_id) if row.actor_id is not None else None,
                automatic=row.actor_id is None and row.action in _AUTOMATIC_ACTIONS,
                type=_type_of(row),
                summary=summarise(row, names),
            )
            for row in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        people=list(actors.values()),
    )


def _pairs_in(pairs: Iterable[tuple[str, str]]) -> ColumnElement[bool]:
    return tuple_(AuditLog.entity, AuditLog.action).in_(list(pairs))


def _shown() -> ColumnElement[bool]:
    return ~_pairs_in(pair for pair, known in AUDIT_PAIRS.items() if known is None)


def _is_type(audit_type: AuditType) -> ColumnElement[bool]:
    if audit_type == "other":
        return ~_pairs_in(AUDIT_PAIRS)
    return _pairs_in(
        pair for pair, known in AUDIT_PAIRS.items() if known and known[0] == audit_type
    )


def _type_of(row: AuditLog) -> AuditType:
    known = AUDIT_PAIRS.get((row.entity, row.action))
    return known[0] if known else "other"


# Names ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Viva:
    user_id: uuid.UUID
    assignment_id: uuid.UUID | None  # null on a practice viva
    attempt: int


@dataclass
class Names:
    """What the IDs in a page of rows stand for. An ID whose record is gone is missing."""

    users: dict[uuid.UUID, str] = field(default_factory=dict)
    assignments: dict[uuid.UUID, str] = field(default_factory=dict)
    # Name and assignment.
    teams: dict[uuid.UUID, tuple[str, uuid.UUID]] = field(default_factory=dict)
    # Student and assignment.
    members: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID]] = field(default_factory=dict)
    accommodations: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID]] = field(default_factory=dict)
    questions: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID]] = field(default_factory=dict)
    vivas: dict[uuid.UUID, _Viva] = field(default_factory=dict)
    turn_vivas: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    # Viva and flag type.
    flags: dict[uuid.UUID, tuple[uuid.UUID, str]] = field(default_factory=dict)
    # Team and Git email.
    aliases: dict[uuid.UUID, tuple[uuid.UUID, str]] = field(default_factory=dict)
    # (viva, question) to its number in the viva, from 1, as on L11.
    question_numbers: dict[tuple[uuid.UUID, uuid.UUID], int] = field(default_factory=dict)


def _values(row: AuditLog) -> dict[str, Any]:
    """The row's `before` and `after` in one, for the IDs both hold."""
    return {**(row.before or {}), **(row.after or {})}


def _id(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _first_question_id(row: AuditLog) -> uuid.UUID | None:
    """A question of a whole selection, which tells its assignment."""
    ids = _values(row).get("question_ids")
    return _id(ids[0]) if isinstance(ids, list) and ids else None


def _load_names(session: Session, rows: list[AuditLog]) -> Names:
    """Every name a page of rows needs, in one query per table, however many rows."""
    names = Names()

    def of(entity: str) -> set[uuid.UUID]:
        return {row.entity_id for row in rows if row.entity == entity}

    def values(*keys: str) -> set[uuid.UUID]:
        found = (_id(side.get(key)) for row in rows for side in _sides(row) for key in keys)
        return {value for value in found if value is not None}

    if ids := of("Turn"):
        for turn_id, viva_id in session.execute(
            select(Turn.id, Turn.session_id).where(Turn.id.in_(ids))
        ):
            names.turn_vivas[turn_id] = viva_id
    if ids := of("Flag"):
        for flag_id, viva_id, flag_type in session.execute(
            select(Flag.id, Flag.session_id, Flag.type).where(Flag.id.in_(ids))
        ):
            names.flags[flag_id] = (viva_id, flag_type)
    if ids := of("GitAlias"):
        for alias_id, team_id, email in session.execute(
            select(GitAlias.id, GitAlias.team_id, GitAlias.git_email).where(GitAlias.id.in_(ids))
        ):
            names.aliases[alias_id] = (team_id, email)
    if ids := of("TeamMember"):
        for member_id, user_id, assignment_id in session.execute(
            select(TeamMember.id, TeamMember.user_id, TeamMember.assignment_id).where(
                TeamMember.id.in_(ids)
            )
        ):
            names.members[member_id] = (user_id, assignment_id)
    if ids := of("Accommodation"):
        for row_id, user_id, assignment_id in session.execute(
            select(Accommodation.id, Accommodation.user_id, Accommodation.assignment_id).where(
                Accommodation.id.in_(ids)
            )
        ):
            names.accommodations[row_id] = (user_id, assignment_id)
    selections = {_first_question_id(row) for row in rows} - {None}
    if ids := of("Question") | selections:
        for question_id, user_id, assignment_id in session.execute(
            select(Question.id, Question.user_id, Question.assignment_id).where(
                Question.id.in_(ids)
            )
        ):
            names.questions[question_id] = (user_id, assignment_id)

    if ids := (
        of("VivaSession")
        | values("session_id")
        | set(names.turn_vivas.values())
        | {viva_id for viva_id, _ in names.flags.values()}
    ):
        for viva_id, user_id, assignment_id, attempt in session.execute(
            select(
                VivaSession.id, VivaSession.user_id, VivaSession.assignment_id, VivaSession.attempt
            ).where(VivaSession.id.in_(ids))
        ):
            names.vivas[viva_id] = _Viva(user_id, assignment_id, attempt)
    if ids := {
        viva_id for row in rows if row.entity == "Score" and (viva_id := _score_viva_id(row))
    }:
        asked: dict[uuid.UUID, int] = {}
        for viva_id, question_id in session.execute(
            select(Turn.session_id, Turn.question_id)
            .where(Turn.session_id.in_(ids), Turn.kind == "question")
            .order_by(Turn.session_id, Turn.seq)
        ):
            asked[viva_id] = asked.get(viva_id, 0) + 1
            names.question_numbers.setdefault((viva_id, question_id), asked[viva_id])
    if ids := values("team_id") | {team_id for team_id, _ in names.aliases.values()}:
        for team_id, name, assignment_id in session.execute(
            select(Team.id, Team.name, Team.assignment_id).where(Team.id.in_(ids))
        ):
            names.teams[team_id] = (name, assignment_id)

    students = [*names.members.values(), *names.accommodations.values(), *names.questions.values()]
    if ids := (
        {assignment_id for _, assignment_id in [*students, *names.teams.values()]}
        | {viva.assignment_id for viva in names.vivas.values() if viva.assignment_id}
        | values("assignment_id")
    ):
        for assignment_id, title in session.execute(
            select(Assignment.id, Assignment.title).where(Assignment.id.in_(ids))
        ):
            names.assignments[assignment_id] = title
    if ids := (
        of("User")
        | values("user_id", "owner_id")
        | {user_id for user_id, _ in students}
        | {viva.user_id for viva in names.vivas.values()}
        | {row.actor_id for row in rows if row.actor_id is not None}
    ):
        for user_id, name in session.execute(
            select(User.id, User.display_name).where(User.id.in_(ids))
        ):
            names.users[user_id] = name
    return names


def _sides(row: AuditLog) -> list[dict[str, Any]]:
    return [side for side in (row.before, row.after) if side]


def _score_viva_id(row: AuditLog) -> uuid.UUID | None:
    return _id(_values(row).get("session_id"))


# One line per row -------------------------------------------------------------------------


_CRITERIA = {
    "understanding": "Understanding",
    "reasoning": "Reasoning",
    "ownership": "Ownership",
}
_OUTCOMES = {"accept": "Accept", "needs_follow_up": "Needs follow-up", "concern": "Concern"}
_CANCEL_REASONS = {
    "removed_from_course": "removed from the course",
    "removed_from_team": "removed from the team",
}
_UNMAP_REASONS = {"team member removed": "left the team", "team member moved": "moved team"}
_RESET_REASONS = {"technical": "technical problem", "second_chance": "second chance"}


def summarise(row: AuditLog, names: Names) -> str:
    """The Change column. Never raises: a row whose record is gone, or that misses a
    value, gets a shorter line."""
    known = AUDIT_PAIRS.get((row.entity, row.action))
    return known[1](row, names) if known else f"Other change ({row.entity}, {row.action})"


def _count_of(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _person(names: Names, value: Any) -> str:
    user_id = _id(value)
    return names.users.get(user_id, "Deleted account") if user_id else "Deleted account"


def _student(names: Names, user_id: Any, assignment_id: uuid.UUID | None) -> str:
    title = names.assignments.get(assignment_id) if assignment_id else None
    person = _person(names, user_id)
    return f"{person}, {title}" if title else person


def _viva_label(names: Names, viva_id: uuid.UUID | None, *, attempt: bool = True) -> str:
    viva = names.vivas.get(viva_id) if viva_id else None
    if viva is None:
        return "Deleted viva"
    label = _student(names, viva.user_id, viva.assignment_id)
    return f"{label}, attempt {viva.attempt}" if attempt and viva.attempt > 1 else label


def _question(row: AuditLog, names: Names) -> str:
    change = {
        "create": "added by hand",
        "select": "selected",
        "unselect": "unselected",
        "drop": "dropped",
        "regenerate": "replaced with a new one",
    }.get(row.action, "text edited")
    if row.action == "edit":
        before, after = row.before or {}, row.after or {}
        effects = []
        if after.get("validator_passed") is False:
            effects.append("it now fails the validator")
        elif before.get("validator_passed") is False and after.get("validator_passed"):
            effects.append("it now passes the validator")
        if before.get("status") == "selected" and after.get("status") == "pool":
            effects.append("was unselected")
        if effects:
            change += f"; {' and '.join(effects)}"
    question = names.questions.get(row.entity_id)
    if question is None:
        return f"Deleted question: {change}"
    return f"{_student(names, *question)}: question {change}"


def _selection(row: AuditLog, names: Names) -> str:
    values = _values(row)
    member = names.members.get(row.entity_id)
    first = _first_question_id(row)
    question = names.questions.get(first) if first else None
    assignment_id = member[1] if member else question[1] if question else None
    who = _student(names, values.get("user_id"), assignment_id)
    if row.action == "regenerate_questions":
        return f"{who}: new question pool requested"
    ids = values.get("question_ids")
    questions = _count_of(len(ids), "question") if isinstance(ids, list) else "questions"
    done = "approved" if row.action == "approve_questions" else "selected by Auto-select"
    return f"{who}: {questions} {done}"


def _score(row: AuditLog, names: Names) -> str:
    before, after = row.before or {}, row.after or {}
    viva_id = _score_viva_id(row)
    question_id = _id(after.get("question_id"))
    number = names.question_numbers.get((viva_id, question_id)) if viva_id and question_id else None
    parts = [_viva_label(names, viva_id)]
    if number is not None:
        parts.append(f"question {number}")
    parts.append(_CRITERIA.get(str(after.get("criterion")), "score"))
    old, new = before.get("value"), after.get("value", "?")
    if before.get("source") == "ai" and "confidence" in before and before["confidence"] is None:
        change = f"not scored → {new}"  # the stored 0 means nothing
    elif old is None:
        change = f"changed to {new}"
    elif before.get("source") == "ai" and old == 0 and "confidence" not in before:
        # Rows from before `confidence` was saved: this 0 may mean "not scored".
        change = f"AI score changed to {new}"
    else:
        change = f"{old} → {new}"
    return f"{', '.join(parts)}: {change}"


def _decision(row: AuditLog, names: Names) -> str:
    before, after = row.before or {}, row.after or {}
    old = _OUTCOMES.get(str(before.get("outcome")))
    new = _OUTCOMES.get(str(after.get("outcome")), "decision saved")
    change = new if old is None else f"{new} (saved again)" if old == new else f"{old} → {new}"
    return f"{_viva_label(names, _id(_values(row).get('session_id')))}: {change}"


def _appeal(row: AuditLog, names: Names) -> str:
    done = "appeal sent" if row.action == "send" else "appeal answered"
    return f"{_viva_label(names, _id(_values(row).get('session_id')))}: {done}"


def _mapping(row: AuditLog, names: Names) -> str:
    def mapped_to(side: dict[str, Any]) -> str:
        if side.get("user_id"):
            return _person(names, side["user_id"])
        return "ignored" if side.get("ignored") else "not mapped"

    alias = names.aliases.get(row.entity_id)
    label = "Deleted Git email"
    if alias is not None:
        team = names.teams.get(alias[0])
        label = f"{team[0]}, {alias[1]}" if team else alias[1]
    line = f"{label}: {mapped_to(row.before or {})} → {mapped_to(row.after or {})}"
    reason = _UNMAP_REASONS.get(str((row.after or {}).get("reason")))
    return f"{line} ({reason})" if reason else line


def _viva(row: AuditLog, names: Names) -> str:
    before, after = row.before or {}, row.after or {}
    viva = names.vivas.get(row.entity_id)
    if row.action == "reset":
        change = f"attempt {viva.attempt} reset" if viva else "reset"
        reason = _RESET_REASONS.get(str(after.get("reason")))
        change = f"{change} ({reason})" if reason else change
        return f"{_viva_label(names, row.entity_id, attempt=False)}: {change}"
    if row.action == "open":
        change = "viva opened"
    elif row.action == "cancel":
        reason = _CANCEL_REASONS.get(str(after.get("reason")))
        change = f"viva cancelled ({reason})" if reason else "viva cancelled"
    elif row.action == "decline_consent":
        change = "consent declined"
    else:
        change = "paused viva continued"
        count = before.get("interruptions")
        if before.get("paused_reason") == "technical_problem":
            change += " after a technical problem"
        elif isinstance(count, int) and count > 0:
            change += f" after {_count_of(count, 'interruption')}"
    return f"{_viva_label(names, row.entity_id)}: {change}"


def _short_viva(row: AuditLog, names: Names) -> str:
    accommodation = names.accommodations.get(row.entity_id)
    who = _student(names, _values(row).get("user_id"), accommodation[1] if accommodation else None)
    count = (row.after or {}).get("short_viva_questions")
    if row.action == "withdraw_short_viva":
        return f"{who}: shorter viva withdrawn"
    size = f" of {_count_of(count, 'question')}" if isinstance(count, int) else ""
    return f"{who}: shorter viva{size} approved"


def _course_member(row: AuditLog, names: Names) -> str:
    values = _values(row)
    role = values.get("role")
    line = f"{_person(names, values.get('user_id'))} removed from the course"
    return f"{line} ({role})" if role else line


def _team_member(row: AuditLog, names: Names) -> str:
    def team(side: dict[str, Any] | None) -> tuple[str, uuid.UUID | None]:
        team_id = _id((side or {}).get("team_id"))
        return (names.teams.get(team_id) if team_id else None) or ("a deleted team", None)

    member = names.members.get(row.entity_id)
    user_id = _values(row).get("user_id") or (member[0] if member else None)
    (source, source_assignment), (target, target_assignment) = team(row.before), team(row.after)
    # Rows from before a move saved the student can't name one who has left the team.
    who = _student(names, user_id, source_assignment or target_assignment)
    if row.action == "remove":
        return f"{who}: removed from {source}"
    return f"{who}: moved from {source} to {target}"


def _mark(row: AuditLog, names: Names) -> str:
    if row.entity == "Turn":
        what, viva_id = "transcript", names.turn_vivas.get(row.entity_id)
        marked, cleared = "marked not accurate", '"not accurate" mark removed'
    else:
        flag = names.flags.get(row.entity_id)
        viva_id = flag[0] if flag else None
        what = f'"{FLAG_TITLES.get(flag[1], flag[1])}" flag' if flag else "flag"
        marked, cleared = "marked not useful", '"not useful" mark removed'
    done = marked if row.action.startswith("mark_") else cleared
    return f"{_viva_label(names, viva_id)}: {what} {done}"


def _data_delete(row: AuditLog, names: Names) -> str:
    after = row.after or {}
    counts = [
        _count_of(after[key], noun)
        for key, noun in (("vivas", "viva"), ("questions", "question"))
        if isinstance(after.get(key), int) and after[key] > 0
    ]
    detail = f" ({', '.join(counts)})" if counts else "" if after else " (nothing was left)"
    if row.entity == "User":
        return f"{_person(names, row.entity_id)}: data deleted{detail}"
    when = " on the retention date" if row.action == "retention_delete" else ""
    return f"All course data deleted{when}{detail}"


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _retention(row: AuditLog, names: Names) -> str:
    old = _date((row.before or {}).get("retention_until"))
    new = _date((row.after or {}).get("retention_until"))
    if old is None or new is None:
        return "Retention date changed"
    change = "earlier" if new < old else "later"
    return f"Retention date moved {change}: {old.day} {old:%b %Y} → {new.day} {new:%b %Y}"


def _ownership(row: AuditLog, names: Names) -> str:
    old = _person(names, (row.before or {}).get("owner_id"))
    return f"Ownership moved from {old} to {_person(names, (row.after or {}).get('owner_id'))}"


def _record_delete(row: AuditLog, names: Names) -> str:
    before = row.before or {}
    title = before.get("title")
    if row.entity == "Assignment":
        return f"Assignment deleted: {title}" if title else "Assignment deleted"
    assignment_id = _id(before.get("assignment_id"))
    assignment_title = (
        names.assignments.get(assignment_id) if assignment_id else None
    ) or before.get("assignment_title")
    if title and assignment_title:
        return f"Team deleted: {title} ({assignment_title})"
    return f"Team deleted: {title}" if title else "Team deleted"


# Every (entity, action) pair the code writes: its type and what writes its line. None
# keeps a pair out of the log. A new write_audit() call needs an entry here: a test fails
# without one, and until then the row shows as "other".
AUDIT_PAIRS: dict[tuple[str, str], tuple[AuditType, Callable[[AuditLog, Names], str]] | None] = {
    ("Question", "create"): ("question_edit", _question),
    ("Question", "select"): ("question_edit", _question),
    ("Question", "unselect"): ("question_edit", _question),
    ("Question", "edit"): ("question_edit", _question),
    ("Question", "drop"): ("question_edit", _question),
    ("Question", "regenerate"): ("question_edit", _question),
    ("TeamMember", "regenerate_questions"): ("question_edit", _selection),
    ("TeamMember", "auto_select_questions"): ("question_edit", _selection),
    ("TeamMember", "approve_questions"): ("question_edit", _selection),
    # A student who is no longer in a team.
    ("User", "auto_select_questions"): ("question_edit", _selection),
    ("User", "approve_questions"): ("question_edit", _selection),
    ("Score", "override"): ("score_override", _score),
    ("Decision", "decide"): ("decision", _decision),
    ("Appeal", "send"): ("decision", _appeal),
    ("Appeal", "reply"): ("decision", _appeal),
    ("GitAlias", "map_author"): ("author_mapping", _mapping),
    ("GitAlias", "unmap_author"): ("author_mapping", _mapping),
    ("VivaSession", "reset"): ("viva_reset", _viva),
    ("VivaSession", "open"): ("viva_change", _viva),
    ("VivaSession", "continue"): ("viva_change", _viva),
    ("VivaSession", "cancel"): ("viva_change", _viva),
    ("VivaSession", "decline_consent"): ("viva_change", _viva),
    ("Accommodation", "approve_short_viva"): ("viva_change", _short_viva),
    ("Accommodation", "withdraw_short_viva"): ("viva_change", _short_viva),
    ("CourseMember", "remove"): ("people_change", _course_member),
    ("TeamMember", "remove"): ("people_change", _team_member),
    ("TeamMember", "move"): ("people_change", _team_member),
    ("Turn", "mark_not_accurate"): ("review_mark", _mark),
    ("Turn", "clear_not_accurate"): ("review_mark", _mark),
    ("Flag", "mark_not_useful"): ("review_mark", _mark),
    ("Flag", "clear_not_useful"): ("review_mark", _mark),
    ("User", "delete_data"): ("course_data", _data_delete),
    ("Course", "delete_data"): ("course_data", _data_delete),
    ("Course", "retention_delete"): ("course_data", _data_delete),
    ("Course", "change_retention"): ("course_data", _retention),
    ("Course", "transfer_ownership"): ("course_data", _ownership),
    ("Assignment", "delete"): ("course_data", _record_delete),
    ("Team", "delete"): ("course_data", _record_delete),
    # Routine, and already saved on the viva.
    ("VivaSession", "consent"): None,
}
