"""Question review and approval (M8, L9), the shorter viva (M5) and Open vivas (L5).

Rules every route here follows:

- Lecturers and tutors of the course may read, edit, select, regenerate and
  approve questions; only lecturers may approve a shorter viva and open vivas
  (M1). Anyone else gets not_found.
- A question a student has seen (`first_shown_at`) cannot be edited, dropped
  or replaced (M8).
- Once a student's viva is open, their selection is frozen, so an open viva
  always keeps the set that was approved. Unseen questions can still be
  reworded, as long as the new text passes the validator.
- Any change to a selection clears its approval (and a shorter viva approved
  for it); it must be approved again.
- Every change writes an audit row in the same transaction.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from vivacode.ai.prompts import load_prompt
from vivacode.ai.redaction import redact_code_text
from vivacode.ai.router import get_router
from vivacode.audit import write_audit
from vivacode.config import Settings
from vivacode.email import Mailer, templates
from vivacode.errors import AppError
from vivacode.models import (
    Accommodation,
    AnalysisFlag,
    Assignment,
    Course,
    CourseMember,
    FunctionUnit,
    HotSpot,
    Job,
    Question,
    Repository,
    RepositoryFile,
    Team,
    TeamMember,
    User,
    VivaSession,
)
from vivacode.questions import generator
from vivacode.questions.selection import QUESTION_TYPES, UNRANKED, Candidate, auto_select, fits_mix
from vivacode.questions.validator import QuestionValidation, validate_question
from vivacode.schemas.assignments import AssignmentSettings, QuestionMix
from vivacode.schemas.common import CourseRole
from vivacode.schemas.common import Job as JobOut
from vivacode.schemas.questions import (
    AccommodationOut,
    AccommodationRequest,
    GeneratedQuestion,
    LowContribution,
    NewQuestion,
    OpenVivasRequest,
    OpenVivasResponse,
    PoolQuestion,
    PoolStudent,
    QuestionChange,
    QuestionCode,
    QuestionPool,
    QuestionStatus,
    ValidatorResult,
)
from vivacode.services.courses import Access, require_course_access
from vivacode.services.jobs import enqueue_job, job_to_schema, latest_jobs_by_target
from vivacode.services.questions import (
    clear_approval,
    hotspot_id_for_question,
    is_seen,
    question_from_result,
    staff_validation_context,
    student_has_seen_questions,
    student_sources,
    student_viva_opened,
)
from vivacode.viva import state_machine
from vivacode.viva.deadlines import default_reset_close

logger = logging.getLogger(__name__)

# Lines shown above and below the cited code (or its function) on L9.
CODE_CONTEXT_LINES = 3
ACTIVE_JOB_STATUSES: tuple[str, ...] = ("queued", "running")
REPLACE_REASON = "The reviewer asked for a different question of the same type and difficulty."
_NOT_CHECKED = "This question has not been checked by the validator yet."
_FROZEN = "This student's viva is open, so their selected questions can't change."
_BY_HAND = "This question was written by hand, so it can't be regenerated. Edit or drop it instead."
_SEEN = "A student has seen this question in a viva, so it can't be changed."


def _not_found() -> AppError:
    return AppError("not_found", "Not found.")


# Loading ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _StudentScope:
    assignment: Assignment
    course: Course
    role: CourseRole
    student: User
    member: TeamMember | None
    team_name: str | None


def _assignment_scope(
    session: Session,
    user: User,
    assignment_id: uuid.UUID,
    access: Access,
    *,
    for_update: bool = False,
) -> tuple[Assignment, Course, CourseRole]:
    assignment = session.get(Assignment, assignment_id, with_for_update=for_update)
    if assignment is None:
        raise _not_found()
    course, role = require_course_access(
        session, user, session.get(Course, assignment.course_id), access
    )
    return assignment, course, role


def _student_scope(
    session: Session,
    user: User,
    student_id: uuid.UUID,
    assignment_id: uuid.UUID,
    access: Access,
) -> _StudentScope:
    """The assignment (checked for the user's access) and one of its course's students."""
    assignment, course, role = _assignment_scope(session, user, assignment_id, access)
    student = session.scalar(
        select(User)
        .join(CourseMember, CourseMember.user_id == User.id)
        .where(
            CourseMember.course_id == course.id,
            CourseMember.role == "student",
            User.id == student_id,
        )
    )
    if student is None:
        raise _not_found()
    row = session.execute(
        select(TeamMember, Team.name)
        .join(Team, Team.id == TeamMember.team_id)
        .where(TeamMember.assignment_id == assignment.id, TeamMember.user_id == student.id)
    ).first()
    member, team_name = (row[0], row[1]) if row is not None else (None, None)
    return _StudentScope(assignment, course, role, student, member, team_name)


def _question_scope(
    session: Session, user: User, question_id: uuid.UUID
) -> tuple[Question, Assignment, Course]:
    """The question, locked for this transaction, if the user is staff of its course."""
    question = session.scalar(select(Question).where(Question.id == question_id).with_for_update())
    if question is None:
        raise _not_found()
    assignment, course, _ = _assignment_scope(session, user, question.assignment_id, "read")
    return question, assignment, course


def _student_questions(
    session: Session,
    assignment_id: uuid.UUID,
    student_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> list[Question]:
    stmt = (
        select(Question)
        .where(Question.assignment_id == assignment_id, Question.user_id == student_id)
        .order_by(Question.created_at.asc(), Question.id.asc())
    )
    if for_update:
        stmt = stmt.with_for_update()
    return list(session.scalars(stmt).all())


def _mix(assignment: Assignment) -> dict[str, int]:
    return AssignmentSettings.model_validate(assignment.settings).question_mix.model_dump()


# Validator results -------------------------------------------------------------------------


def validator_result(validation_log: list[dict[str, Any]]) -> ValidatorResult:
    """The latest validator run in a question's log: the checks with the highest
    try number (M7). Markers that are not checks are skipped."""
    checks = [
        entry
        for entry in validation_log
        if isinstance(entry, dict) and entry.get("check") not in ("dropped", "replaced")
    ]
    if not checks:
        return ValidatorResult(passed=False, message=_NOT_CHECKED)
    last_try = max(int(entry.get("try_number", 0)) for entry in checks)
    failed = [
        entry
        for entry in checks
        if int(entry.get("try_number", 0)) == last_try and not entry.get("ok")
    ]
    if failed:
        return ValidatorResult(passed=False, message=str(failed[0].get("detail") or _NOT_CHECKED))
    return ValidatorResult(passed=True, message=None)


def _passes(question: Question) -> bool:
    return validator_result(question.validation_log).passed


def _next_try_number(validation_log: list[dict[str, Any]]) -> int:
    numbers = [
        int(entry.get("try_number", 0)) for entry in validation_log if isinstance(entry, dict)
    ]
    return max(numbers, default=0) + 1


def _as_generated(question: Question, *, text: str | None = None) -> GeneratedQuestion:
    return GeneratedQuestion(
        text=text if text is not None else question.text,
        type=question.type,  # type: ignore[arg-type]
        difficulty=question.difficulty,  # type: ignore[arg-type]
        file_path=question.file_path,
        start_line=question.start_line,
        end_line=question.end_line,
        snippet=question.snippet,
        expected_points=list(question.expected_points),
    )


# Status ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class StudentQuestionState:
    """Where one student's questions stand, for L5, L9 and the approval gate."""

    status: QuestionStatus
    selected: int
    approved: bool
    # Has questions the AI wrote, not only ones written by hand (S8).
    generated: bool


def is_approved(
    questions: Iterable[Question], mix: dict[str, int], short_viva_questions: int | None
) -> bool:
    """The approval gate (M8): a selection, every question of it valid and
    approved, that fits the mix or the shorter viva approved for it (M5)."""
    selected = [q for q in questions if q.status == "selected"]
    if not selected or any(q.approved_at is None or not _passes(q) for q in selected):
        return False
    if short_viva_questions is not None:
        return len(selected) == short_viva_questions
    return fits_mix((q.type for q in selected), mix)


def _short_viva_by_student(
    session: Session, assignment_id: uuid.UUID, student_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int | None]:
    if not student_ids:
        return {}
    rows = session.execute(
        select(Accommodation.user_id, Accommodation.short_viva_questions).where(
            Accommodation.assignment_id == assignment_id,
            Accommodation.user_id.in_(student_ids),
        )
    ).all()
    return {user_id: short for user_id, short in rows}


def _active_generation(
    session: Session, assignment_id: uuid.UUID, members: dict[uuid.UUID, uuid.UUID]
) -> tuple[bool, set[uuid.UUID]]:
    """Whether the assignment's generation job is running, and which students'
    own pool regeneration is (`members` maps TeamMember id to student id)."""
    assignment_job = latest_jobs_by_target(session, "generate", [assignment_id]).get(assignment_id)
    member_jobs = latest_jobs_by_target(session, "generate", list(members))
    students = {
        members[member_id]
        for member_id, job in member_jobs.items()
        if job.status in ACTIVE_JOB_STATUSES
    }
    return (
        assignment_job is not None and assignment_job.status in ACTIVE_JOB_STATUSES,
        students,
    )


def student_question_states(
    session: Session, assignment: Assignment, student_ids: list[uuid.UUID]
) -> dict[uuid.UUID, StudentQuestionState]:
    """Each student's question status and selected count (L5 student list, L9).

    `generating` while the assignment's generation job runs (for students in a
    team) or the student's own pool regeneration does; `waiting` with no
    questions yet; `approved` when the selection passes the approval gate;
    otherwise `needs_approval`.
    """
    if not student_ids:
        return {}
    mix = _mix(assignment)
    questions_by_student: dict[uuid.UUID, list[Question]] = {}
    for question in session.scalars(
        select(Question).where(
            Question.assignment_id == assignment.id, Question.user_id.in_(student_ids)
        )
    ):
        questions_by_student.setdefault(question.user_id, []).append(question)
    members = dict(
        session.execute(
            select(TeamMember.id, TeamMember.user_id).where(
                TeamMember.assignment_id == assignment.id, TeamMember.user_id.in_(student_ids)
            )
        ).all()
    )
    in_team = set(members.values())
    assignment_running, regenerating = _active_generation(session, assignment.id, members)
    shorts = _short_viva_by_student(session, assignment.id, student_ids)

    states: dict[uuid.UUID, StudentQuestionState] = {}
    for student_id in student_ids:
        questions = questions_by_student.get(student_id, [])
        selected = sum(1 for q in questions if q.status == "selected")
        approved = is_approved(questions, mix, shorts.get(student_id))
        status: QuestionStatus
        if student_id in regenerating or (assignment_running and student_id in in_team):
            status = "generating"
        elif not questions:
            status = "waiting"
        elif approved:
            status = "approved"
        else:
            status = "needs_approval"
        generated = any(q.source == "ai" for q in questions)
        states[student_id] = StudentQuestionState(status, selected, approved, generated)
    return states


# The pool ----------------------------------------------------------------------------------


def _student_repository_ids(
    session: Session, assignment_id: uuid.UUID, student_id: uuid.UUID
) -> list[uuid.UUID]:
    return list(
        session.scalars(
            select(Repository.id)
            .join(TeamMember, TeamMember.team_id == Repository.team_id)
            .where(TeamMember.assignment_id == assignment_id, TeamMember.user_id == student_id)
        ).all()
    )


def _pool_questions(
    session: Session,
    assignment_id: uuid.UUID,
    student_id: uuid.UUID,
    questions: list[Question],
    *,
    include_dropped: bool = False,
) -> list[PoolQuestion]:
    """The questions with their code: the cited lines, or the hot-spot function
    around them, plus a few lines either side. Dropped questions are left out
    unless asked for (the answer to dropping one)."""
    if not questions:
        return []
    repository_ids = _student_repository_ids(session, assignment_id, student_id)
    paths = {q.file_path for q in questions}
    contents: dict[str, str] = {}
    if repository_ids:
        for path, content in session.execute(
            select(RepositoryFile.file_path, RepositoryFile.content).where(
                RepositoryFile.repository_id.in_(repository_ids),
                RepositoryFile.file_path.in_(paths),
                RepositoryFile.content.is_not(None),
            )
        ):
            contents.setdefault(path, content)
    hotspot_ids = {q.hotspot_id for q in questions if q.hotspot_id is not None}
    units: dict[uuid.UUID, tuple[int, int, int]] = {}
    if hotspot_ids:
        for hotspot_id, start, end, rank in session.execute(
            select(HotSpot.id, FunctionUnit.start_line, FunctionUnit.end_line, HotSpot.rank)
            .join(FunctionUnit, FunctionUnit.id == HotSpot.function_id)
            .where(HotSpot.id.in_(hotspot_ids))
        ):
            units[hotspot_id] = (start, end, rank)

    def code_for(question: Question) -> QuestionCode:
        content = contents.get(question.file_path)
        if content is None:
            return QuestionCode(
                path=question.file_path, first_line=question.start_line, text=question.snippet
            )
        lines = content.splitlines()
        start, end = question.start_line, question.end_line
        unit = units.get(question.hotspot_id) if question.hotspot_id is not None else None
        if unit is not None and unit[0] <= start and end <= unit[1]:
            start, end = unit[0], unit[1]
        first = max(1, start - CODE_CONTEXT_LINES)
        last = min(len(lines), end + CODE_CONTEXT_LINES)
        return QuestionCode(
            path=question.file_path, first_line=first, text="\n".join(lines[first - 1 : last])
        )

    type_order = {question_type: index for index, question_type in enumerate(QUESTION_TYPES)}
    shown = sorted(
        (q for q in questions if include_dropped or q.status != "dropped"),
        key=lambda q: (type_order.get(q.type, len(type_order)), q.created_at, q.id),
    )
    return [
        PoolQuestion(
            id=q.id,
            type=q.type,  # type: ignore[arg-type]
            difficulty=q.difficulty,  # type: ignore[arg-type]
            text=q.text,
            file_path=q.file_path,
            start_line=q.start_line,
            end_line=q.end_line,
            code=code_for(q),
            expected_points=list(q.expected_points),
            source=q.source,  # type: ignore[arg-type]
            validator=validator_result(q.validation_log),
            selected=q.status == "selected",
            locked=is_seen(q),
        )
        for q in shown
    ]


def _low_contribution(
    session: Session, assignment_id: uuid.UUID, student_id: uuid.UUID
) -> LowContribution:
    repository_ids = _student_repository_ids(session, assignment_id, student_id)
    if not repository_ids:
        return LowContribution(flagged=False, detail=None)
    flags = list(
        session.scalars(
            select(AnalysisFlag)
            .where(
                AnalysisFlag.repository_id.in_(repository_ids),
                AnalysisFlag.user_id == student_id,
                AnalysisFlag.type == "low_contribution",
            )
            # The job's count of valid questions says most on L9, so it comes first.
            .order_by((AnalysisFlag.source == "question_generation").desc(), AnalysisFlag.id)
        ).all()
    )
    if not flags:
        return LowContribution(flagged=False, detail=None)
    return LowContribution(flagged=True, detail=flags[0].detail)


def _has_low_contribution(
    session: Session, assignment_id: uuid.UUID, student_id: uuid.UUID
) -> bool:
    return _low_contribution(session, assignment_id, student_id).flagged


def _pool(session: Session, scope: _StudentScope) -> QuestionPool:
    assignment, student = scope.assignment, scope.student
    questions = _student_questions(session, assignment.id, student.id)
    state = student_question_states(session, assignment, [student.id])[student.id]
    short = _short_viva_by_student(session, assignment.id, [student.id]).get(student.id)
    approved_at = (
        max(q.approved_at for q in questions if q.status == "selected" and q.approved_at)
        if state.approved
        else None
    )
    regenerate_job: JobOut | None = None
    if scope.member is not None:
        latest = latest_jobs_by_target(session, "generate", [scope.member.id]).get(scope.member.id)
        if latest is not None and latest.status != "done":
            regenerate_job = job_to_schema(latest)
    return QuestionPool(
        student=PoolStudent(id=student.id, name=student.display_name, team=scope.team_name),
        status=state.status,
        mix=QuestionMix.model_validate(_mix(assignment)),
        questions=_pool_questions(session, assignment.id, student.id, questions),
        approved_at=approved_at,
        low_contribution=_low_contribution(session, assignment.id, student.id),
        short_viva_questions=short,
        regenerate_job=regenerate_job,
    )


def get_question_pool(
    session: Session, user: User, student_id: uuid.UUID, assignment_id: uuid.UUID
) -> QuestionPool:
    """GET /students/{id}/questions?assignment=: the pool with its code (L9)."""
    scope = _student_scope(session, user, student_id, assignment_id, "read")
    return _pool(session, scope)


def _pool_question(session: Session, question: Question) -> PoolQuestion:
    return _pool_questions(
        session, question.assignment_id, question.user_id, [question], include_dropped=True
    )[0]


# One question -------------------------------------------------------------------------------


def _audit_question(
    session: Session,
    course: Course,
    user: User,
    question: Question,
    action: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="Question",
        entity_id=question.id,
        action=action,
        before=before,
        after=after,
    )


def change_question(
    session: Session, user: User, question_id: uuid.UUID, payload: QuestionChange
) -> PoolQuestion:
    """PATCH /questions/{id}: select, unselect, edit the text (validated again) or drop."""
    question, assignment, course = _question_scope(session, user, question_id)
    if question.status == "dropped":
        raise AppError("conflict", "This question was dropped.")
    student_id = question.user_id
    frozen = student_viva_opened(session, assignment.id, student_id)
    was_selected = question.status == "selected"

    if payload.selected is not None:
        if payload.selected == was_selected:
            result = _pool_question(session, question)
            session.rollback()
            return result
        if frozen:
            raise AppError("conflict", _FROZEN)
        if payload.selected and is_seen(question):
            raise AppError("conflict", _SEEN)
        if payload.selected and not _passes(question):
            raise AppError("conflict", "A question that failed the validator can't be selected.")
        question.status = "selected" if payload.selected else "pool"
        clear_approval(session, assignment.id, student_id)
        _audit_question(
            session,
            course,
            user,
            question,
            "select" if payload.selected else "unselect",
            {"status": "selected" if was_selected else "pool"},
            {"status": question.status},
        )
    elif payload.text is not None:
        if is_seen(question):
            raise AppError("conflict", _SEEN)
        if payload.text == question.text:
            result = _pool_question(session, question)
            session.rollback()
            return result
        context = staff_validation_context(session, assignment.id, student_id)
        try_number = _next_try_number(question.validation_log)
        validation = validate_question(
            _as_generated(question, text=payload.text), context, try_number=try_number
        )
        if was_selected and frozen and not validation.valid:
            failed = next(check.detail for check in validation.checks if not check.ok)
            raise AppError(
                "conflict",
                f"The new text fails the validator ({failed}) and the question is in an "
                "open viva, so it was not saved.",
            )
        passed_before = _passes(question)
        question.text = payload.text
        question.validation_log = [
            *question.validation_log,
            *(asdict(check) for check in validation.checks),
        ]
        if was_selected and not frozen:
            clear_approval(session, assignment.id, student_id)
            if not validation.valid:
                question.status = "pool"
        _audit_question(
            session,
            course,
            user,
            question,
            "edit",
            {"validator_passed": passed_before, "status": "selected" if was_selected else "pool"},
            {"validator_passed": validation.valid, "status": question.status},
        )
    else:
        if is_seen(question):
            raise AppError("conflict", _SEEN)
        if was_selected and frozen:
            raise AppError("conflict", _FROZEN)
        question.status = "dropped"
        if was_selected:
            clear_approval(session, assignment.id, student_id)
        _audit_question(
            session,
            course,
            user,
            question,
            "drop",
            {"status": "selected" if was_selected else "pool"},
            {"status": "dropped"},
        )

    session.flush()
    result = _pool_question(session, question)
    session.commit()
    return result


def regenerate_question(
    session: Session, user: User, settings: Settings, question_id: uuid.UUID
) -> PoolQuestion:
    """POST /questions/{id}/regenerate: replace one question with a new one of
    the same type and difficulty. The old one is kept as dropped; the new one
    takes its place in the selection."""
    question, assignment, course = _question_scope(session, user, question_id)
    if question.status == "dropped":
        raise AppError("conflict", "This question was dropped.")
    if question.source == "manual":
        raise AppError("conflict", _BY_HAND)
    if is_seen(question):
        raise AppError("conflict", _SEEN)
    student_id = question.user_id
    was_selected = question.status == "selected"
    if was_selected and student_viva_opened(session, assignment.id, student_id):
        raise AppError("conflict", _FROZEN)

    sources = student_sources(session, assignment.id, student_id)
    if sources is None or not sources.hotspot_payload:
        raise AppError(
            "conflict", "There is no analysed code of this student's to ask a new question about."
        )
    prompt = load_prompt("question_generation")
    previous = _as_generated(question)
    redacted_previous = previous.model_copy(
        update={
            "text": redact_code_text(previous.text, author_names=sources.author_names),
            "snippet": redact_code_text(previous.snippet, author_names=sources.author_names),
        }
    )
    result = generator.regenerate_question(
        get_router(session, settings),
        prompt,
        sources.validation_context,
        sources.hotspot_payload,
        previous=redacted_previous,
        reason=REPLACE_REASON,
        course_id=assignment.course_id,
    )
    if result.question is None or not result.valid:
        raise AppError(
            "conflict",
            "No valid replacement could be built. Try again, or edit the question instead.",
        )

    replacement = question_from_result(
        result,
        student_id=student_id,
        assignment_id=assignment.id,
        hotspot_id=hotspot_id_for_question(result.question, sources.hotspots),
        prompt=prompt,
        status=question.status,
        original_files=sources.original_files,
    )
    session.add(replacement)
    question.status = "dropped"
    if was_selected:
        clear_approval(session, assignment.id, student_id)
    session.flush()
    _audit_question(
        session,
        course,
        user,
        question,
        "regenerate",
        {"status": "selected" if was_selected else "pool"},
        {"status": "dropped", "replacement_id": str(replacement.id)},
    )
    pool_question = _pool_question(session, replacement)
    session.commit()
    return pool_question


# One student's pool --------------------------------------------------------------------------


def _require_analysed_repository(session: Session, member: TeamMember) -> None:
    has_analysed_repo = session.scalar(
        select(func.count())
        .select_from(Repository)
        .where(Repository.team_id == member.team_id, Repository.status == "analysed")
    )
    if not has_analysed_repo:
        raise AppError("conflict", "This student's team has no analysed repository yet.")


def _rejected_by_validator(validation: QuestionValidation, line_count: int) -> AppError:
    """Why a question written by hand was not saved: each failed check, on the field of
    the form that fixes it."""
    failed = {check.check: check.detail for check in validation.checks if not check.ok}
    fields: dict[str, str] = {}
    if "file_exists" in failed:
        # Every other check then fails too, for the same reason.
        fields["file_path"] = failed["file_exists"]
    else:
        if "snippet_matches_lines" in failed:
            # The snippet comes from the file, so only a wrong range can fail this.
            fields["end_line"] = (
                f"The cited lines don't exist: this file has {line_count} lines."
                if validation.question is not None and validation.question.end_line > line_count
                else "The cited lines are empty."
            )
        elif "lines_owned_by_student" in failed:
            fields["start_line"] = failed["lines_owned_by_student"]
        if "identifiers_exist" in failed:
            fields["text"] = failed["identifiers_exist"]
    return AppError(
        "validation_error",
        "The question was not saved, because it fails the validator: " + " ".join(fields.values()),
        fields=fields,
    )


def add_question(
    session: Session,
    user: User,
    student_id: uuid.UUID,
    assignment_id: uuid.UUID,
    payload: NewQuestion,
) -> PoolQuestion:
    """POST /students/{id}/questions?assignment=: add a question written by hand (S8).

    It passes or fails the validator exactly like an AI question (M7). One that fails is
    not saved, because only the text can be changed afterwards. It joins the pool
    unselected, so an approved selection stays approved.
    """
    scope = _student_scope(session, user, student_id, assignment_id, "read")
    assignment, member = scope.assignment, scope.member
    if member is None:
        raise AppError("conflict", "This student isn't in a team for this assignment.")
    # The same lock as regenerate_pool(), so neither starts while the other is being saved.
    session.refresh(member, with_for_update=True)
    if student_viva_opened(session, assignment.id, student_id):
        raise AppError("conflict", _FROZEN)
    assignment_running, regenerating = _active_generation(
        session, assignment.id, {member.id: student_id}
    )
    if assignment_running or regenerating:
        raise AppError(
            "conflict",
            "This student's questions are being generated. Add yours when that finishes.",
        )
    _require_analysed_repository(session, member)

    context = staff_validation_context(session, assignment.id, student_id)
    source = context.files.get(payload.file_path)
    lines = source.content.splitlines() if source is not None else []
    snippet = (
        "\n".join(lines[payload.start_line - 1 : payload.end_line])
        if payload.end_line <= len(lines)
        else ""
    )
    generated = GeneratedQuestion(
        text=payload.text,
        type=payload.type,
        difficulty=payload.difficulty,
        file_path=payload.file_path,
        start_line=payload.start_line,
        end_line=payload.end_line,
        # With no code on those lines, a stand-in that matches nothing lets the validator
        # say which check failed.
        snippet=snippet if snippet.strip() else "?",
        expected_points=payload.expected_points,
    )
    validation = validate_question(generated, context)
    if not validation.valid:
        raise _rejected_by_validator(validation, len(lines))

    question = Question(
        user_id=student_id,
        assignment_id=assignment.id,
        text=generated.text,
        type=generated.type,
        difficulty=generated.difficulty,
        file_path=generated.file_path,
        start_line=generated.start_line,
        end_line=generated.end_line,
        snippet=generated.snippet,
        expected_points=generated.expected_points,
        source="manual",
        status="pool",
        validation_log=[asdict(check) for check in validation.checks],
    )
    session.add(question)
    session.flush()
    _audit_question(
        session,
        scope.course,
        user,
        question,
        "create",
        None,
        {"source": "manual", "status": "pool"},
    )
    result = _pool_question(session, question)
    session.commit()
    return result


def regenerate_pool(
    session: Session, user: User, student_id: uuid.UUID, assignment_id: uuid.UUID
) -> JobOut:
    """POST /students/{id}/questions/regenerate?assignment=: a job that builds a
    new pool for one student and replaces the old one when it succeeds.
    Repeating it while the job is queued or running returns that job."""
    scope = _student_scope(session, user, student_id, assignment_id, "read")
    assignment, member = scope.assignment, scope.member
    if member is None:
        raise AppError("conflict", "This student isn't in a team for this assignment.")
    session.refresh(member, with_for_update=True)
    if student_viva_opened(session, assignment.id, student_id) or student_has_seen_questions(
        session, assignment.id, student_id
    ):
        raise AppError("conflict", "This student's viva is open, so their questions are kept.")
    assignment_job = latest_jobs_by_target(session, "generate", [assignment.id]).get(assignment.id)
    if assignment_job is not None and assignment_job.status in ACTIVE_JOB_STATUSES:
        raise AppError("conflict", "Questions are being generated for the whole assignment.")
    _require_analysed_repository(session, member)
    latest = latest_jobs_by_target(session, "generate", [member.id]).get(member.id)
    if latest is not None and latest.status in ACTIVE_JOB_STATUSES:
        result = job_to_schema(latest)
        session.rollback()
        return result

    job = enqueue_job(session, job_type="generate", target_id=member.id, course_id=scope.course.id)
    write_audit(
        session,
        course_id=scope.course.id,
        actor_id=user.id,
        entity="TeamMember",
        entity_id=member.id,
        action="regenerate_questions",
        after={"job_id": str(job.id), "user_id": str(student_id)},
    )
    session.commit()
    session.refresh(job)
    return job_to_schema(job)


def change_selection(
    session: Session,
    user: User,
    student_id: uuid.UUID,
    assignment_id: uuid.UUID,
    action: str,
) -> QuestionPool:
    """POST /students/{id}/questions/selection: `auto` selects the questions that
    best fit the mix; `approve` approves the current selection (M8)."""
    scope = _student_scope(session, user, student_id, assignment_id, "read")
    assignment = scope.assignment
    questions = _student_questions(session, assignment.id, student_id, for_update=True)
    if student_viva_opened(session, assignment.id, student_id):
        raise AppError("conflict", _FROZEN)
    mix = _mix(assignment)
    audit_target = scope.member.id if scope.member is not None else student_id
    audit_entity = "TeamMember" if scope.member is not None else "User"

    if action == "auto":
        hotspot_ranks = dict(
            session.execute(
                select(HotSpot.id, HotSpot.rank).where(
                    HotSpot.id.in_({q.hotspot_id for q in questions if q.hotspot_id is not None})
                )
            ).all()
        )
        candidates = [
            Candidate(
                id=q.id,
                type=q.type,
                difficulty=q.difficulty,
                rank=hotspot_ranks.get(q.hotspot_id, UNRANKED) if q.hotspot_id else UNRANKED,
                hotspot_id=q.hotspot_id,
                order=index,
            )
            for index, q in enumerate(questions)
            if q.status in ("pool", "selected") and not is_seen(q) and _passes(q)
        ]
        if not candidates:
            raise AppError("conflict", "There are no valid questions to select.")
        chosen = set(auto_select(candidates, mix))
        for q in questions:
            if q.status in ("pool", "selected"):
                q.status = "selected" if q.id in chosen else "pool"
        clear_approval(session, assignment.id, student_id)
        write_audit(
            session,
            course_id=scope.course.id,
            actor_id=user.id,
            entity=audit_entity,
            entity_id=audit_target,
            action="auto_select_questions",
            after={"user_id": str(student_id), "question_ids": sorted(str(i) for i in chosen)},
        )
    else:
        selected = [q for q in questions if q.status == "selected"]
        if not selected:
            raise AppError("conflict", "Select the questions to approve first.")
        if any(is_seen(q) for q in selected):
            raise AppError("conflict", _SEEN)
        if any(not _passes(q) for q in selected):
            raise AppError("conflict", "A selected question fails the validator.")
        if not fits_mix((q.type for q in selected), mix):
            raise AppError(
                "conflict",
                "The selection doesn't fit the question mix. For a shorter viva, "
                "approve it under Low contribution instead.",
            )
        short = _short_viva_by_student(session, assignment.id, [student_id]).get(student_id)
        if is_approved(questions, mix, None) and short is None:
            result = _pool(session, scope)
            session.rollback()
            return result
        now = datetime.now(UTC)
        for q in selected:
            q.approved_at = now
        accommodation = _accommodation(session, assignment.id, student_id)
        if accommodation is not None:
            accommodation.short_viva_questions = None
        write_audit(
            session,
            course_id=scope.course.id,
            actor_id=user.id,
            entity=audit_entity,
            entity_id=audit_target,
            action="approve_questions",
            after={
                "user_id": str(student_id),
                "question_ids": sorted(str(q.id) for q in selected),
            },
        )

    session.flush()
    result = _pool(session, scope)
    session.commit()
    return result


# Shorter viva (M5) ---------------------------------------------------------------------------


def _accommodation(
    session: Session, assignment_id: uuid.UUID, student_id: uuid.UUID
) -> Accommodation | None:
    return session.scalar(
        select(Accommodation)
        .where(Accommodation.assignment_id == assignment_id, Accommodation.user_id == student_id)
        .with_for_update()
    )


def _accommodation_out(
    accommodation: Accommodation | None, assignment_id: uuid.UUID, student_id: uuid.UUID
) -> AccommodationOut:
    return AccommodationOut(
        student_id=student_id,
        assignment_id=assignment_id,
        short_viva_questions=accommodation.short_viva_questions if accommodation else None,
        extra_time_pct=accommodation.extra_time_pct if accommodation else 0,
        extended_until=accommodation.extended_until if accommodation else None,
        text_mode=accommodation.text_mode if accommodation else False,
        note=accommodation.note if accommodation else None,
    )


def set_accommodation(
    session: Session,
    user: User,
    student_id: uuid.UUID,
    assignment_id: uuid.UUID,
    payload: AccommodationRequest,
) -> AccommodationOut:
    """PUT /students/{id}/accommodation?assignment=: approve a shorter viva of the
    selected questions for a student with the Low contribution flag (M5), or
    withdraw it with `null`. Lecturers only (M1)."""
    scope = _student_scope(session, user, student_id, assignment_id, "write")
    assignment = scope.assignment
    questions = _student_questions(session, assignment.id, student_id, for_update=True)
    if student_viva_opened(session, assignment.id, student_id):
        raise AppError("conflict", _FROZEN)
    accommodation = _accommodation(session, assignment.id, student_id)
    before = accommodation.short_viva_questions if accommodation is not None else None
    count = payload.short_viva_questions

    if count is None:
        if before is None:
            result = _accommodation_out(accommodation, assignment.id, student_id)
            session.rollback()
            return result
        clear_approval(session, assignment.id, student_id)
    else:
        if not _has_low_contribution(session, assignment.id, student_id):
            raise AppError(
                "conflict", "A shorter viva can only be approved for a Low contribution flag."
            )
        selected = [q for q in questions if q.status == "selected"]
        if any(is_seen(q) for q in selected):
            raise AppError("conflict", _SEEN)
        if any(not _passes(q) for q in selected):
            raise AppError("conflict", "A selected question fails the validator.")
        if len(selected) != count:
            raise AppError(
                "conflict",
                f"Select exactly {count} questions for a shorter viva of {count}; "
                f"{len(selected)} are selected.",
            )
        if accommodation is None:
            accommodation = Accommodation(user_id=student_id, assignment_id=assignment.id)
            session.add(accommodation)
        accommodation.short_viva_questions = count
        now = datetime.now(UTC)
        for q in selected:
            q.approved_at = now
    assert accommodation is not None
    if payload.note is not None:
        accommodation.note = payload.note or None

    session.flush()
    write_audit(
        session,
        course_id=scope.course.id,
        actor_id=user.id,
        entity="Accommodation",
        entity_id=accommodation.id,
        action="approve_short_viva" if count is not None else "withdraw_short_viva",
        before={"user_id": str(student_id), "short_viva_questions": before},
        after={"user_id": str(student_id), "short_viva_questions": count},
    )
    result = _accommodation_out(accommodation, assignment.id, student_id)
    session.commit()
    return result


# Open vivas -------------------------------------------------------------------------------


def _date_before_reset(earlier: list[VivaSession]) -> datetime | None:
    """The own closing date of the attempt that was reset, or None (M20).

    An attempt cancelled before it opened never got a date unless staff chose
    one, so the attempt before it is used.
    """
    for attempt in reversed(earlier):
        if attempt.deadline_override is not None or attempt.state != state_machine.CANCELLED:
            return attempt.deadline_override
    return None


def _resolve_open_deadline(
    viva: VivaSession | None,
    assignment: Assignment,
    accommodation: Accommodation | None,
    *,
    had_reset: bool,
    date_before_reset: datetime | None,
    now: datetime,
) -> tuple[datetime, datetime | None]:
    """Return `(closes_at, deadline_override)` for an attempt being opened now.

    - A date staff chose at the reset (`deadline_override`) is used as it is
      while it is still ahead.
    - A reopened attempt without one, or whose date passed before it opened,
      gets the default (`default_reset_close()`, M20): its 48-hour minimum
      starts now, not when the reset was clicked, and a later date the student
      had before the reset is kept.
    """
    base_close = (
        accommodation.extended_until
        if accommodation is not None and accommodation.extended_until is not None
        else assignment.viva_closes_at
    )
    override = viva.deadline_override if viva is not None else None

    if override is not None and now < override:
        return override, override

    if had_reset:
        closes_at = default_reset_close(base_close, date_before_reset, now=now)
        return closes_at, (closes_at if closes_at != base_close else None)

    if now >= base_close:
        raise AppError(
            "viva_window_closed",
            "The viva window has closed. Move its closing date on Settings first.",
        )
    return base_close, None


def open_vivas(
    session: Session,
    mailer: Mailer,
    user: User,
    assignment_id: uuid.UUID,
    payload: OpenVivasRequest,
    *,
    now: datetime | None = None,
) -> OpenVivasResponse:
    """POST /assignments/{id}/vivas/open: open the chosen students' vivas and
    email them (L5). Lecturers only (M1).

    The approval gate (M8): every chosen student must be in a team and have an
    approved selection, or nothing opens. A student whose newest attempt is
    already open (or finished/expired) is skipped and not counted; a newest
    attempt in `not_open` or `cancelled` can be opened. Reopened attempts (M20)
    require unseen selected questions, start their 48-hour default minimum when
    opened, and honor a `deadline_override` that is still ahead.
    """
    assignment, course, _ = _assignment_scope(
        session, user, assignment_id, "write", for_update=True
    )
    current_time = now or datetime.now(UTC)
    student_ids = list(dict.fromkeys(payload.student_ids))
    in_team = set(
        session.scalars(
            select(TeamMember.user_id).where(
                TeamMember.assignment_id == assignment.id, TeamMember.user_id.in_(student_ids)
            )
        ).all()
    )
    if len(in_team) != len(student_ids):
        raise AppError(
            "validation_error",
            "Invalid request.",
            fields={"student_ids": "Every student must be in a team of this assignment."},
        )
    # Lock the questions so an approval can't change while the gate is checked.
    questions_by_student: dict[uuid.UUID, list[Question]] = {
        student_id: _student_questions(session, assignment.id, student_id, for_update=True)
        for student_id in student_ids
    }
    states = student_question_states(session, assignment, student_ids)
    not_ready = [sid for sid in student_ids if not states[sid].approved]
    if not_ready:
        raise AppError(
            "conflict",
            f"{len(not_ready)} of the chosen students don't have approved questions yet, "
            "so no viva was opened.",
        )

    sessions_by_student: dict[uuid.UUID, list[VivaSession]] = {}
    for viva in session.scalars(
        select(VivaSession)
        .where(VivaSession.assignment_id == assignment.id, VivaSession.user_id.in_(student_ids))
        .order_by(VivaSession.attempt.asc())
        .with_for_update()
    ):
        sessions_by_student.setdefault(viva.user_id, []).append(viva)

    accommodations: dict[uuid.UUID, Accommodation] = {
        acc.user_id: acc
        for acc in session.scalars(
            select(Accommodation).where(
                Accommodation.assignment_id == assignment.id,
                Accommodation.user_id.in_(student_ids),
            )
        )
    }

    # Check window and unseen-question gate for every student about to open before mutating.
    to_open: list[tuple[uuid.UUID, VivaSession | None, datetime, datetime | None, bool]] = []
    for student_id in student_ids:
        vivas = sessions_by_student.get(student_id, [])
        latest = vivas[-1] if vivas else None
        if latest is None or latest.state == state_machine.CANCELLED:
            viva = None
        elif latest.state == "not_open":
            viva = latest
        else:
            continue  # already open, or finished: a new attempt is a reset (M20)
        had_reset = any(v.state == "reset" for v in vivas)
        closes_at, new_override = _resolve_open_deadline(
            viva,
            assignment,
            accommodations.get(student_id),
            had_reset=had_reset,
            date_before_reset=_date_before_reset([v for v in vivas if v is not viva]),
            now=current_time,
        )
        if any(is_seen(q) for q in questions_by_student[student_id] if q.status == "selected"):
            raise AppError(
                "conflict",
                "A selected question has already been shown to this student. "
                "Replace it with an unseen question before opening.",
            )
        to_open.append((student_id, viva, closes_at, new_override, had_reset))

    if not to_open and current_time >= assignment.viva_closes_at:
        raise AppError(
            "viva_window_closed",
            "The viva window has closed. Move its closing date on Settings first.",
        )

    opened: list[tuple[VivaSession, datetime, bool]] = []
    for student_id, viva, closes_at, new_override, had_reset in to_open:
        if viva is None:
            vivas = sessions_by_student.get(student_id, [])
            viva = VivaSession(
                user_id=student_id,
                assignment_id=assignment.id,
                attempt=max((v.attempt for v in vivas), default=0) + 1,
                state="not_open",
            )
            session.add(viva)
            session.flush()
        viva.deadline_override = new_override
        previous = state_machine.transition(viva, "ready")
        write_audit(
            session,
            course_id=course.id,
            actor_id=user.id,
            entity="VivaSession",
            entity_id=viva.id,
            action="open",
            before={"state": previous},
            after={"state": viva.state, "user_id": str(student_id)},
        )
        opened.append((viva, closes_at, had_reset))

    if opened and assignment.vivas_opened_at is None:
        assignment.vivas_opened_at = current_time
    session.commit()

    # Sent after the commit, so the locks aren't held while emails go out. A
    # failed send is kept as a failed EmailLog row and never fails the request.
    students = {
        student.id: student
        for student in session.scalars(
            select(User).where(User.id.in_([viva.user_id for viva, _, _ in opened]))
        )
    }
    for viva, closes_at, had_reset in opened:
        student = students[viva.user_id]
        rendered = (
            templates.viva_reopened(
                frontend_url=mailer.frontend_url,
                student_name=student.display_name,
                assignment_title=assignment.title,
                course_name=course.name,
                closes_at=closes_at,
            )
            if had_reset
            else templates.vivas_open(
                frontend_url=mailer.frontend_url,
                student_name=student.display_name,
                assignment_title=assignment.title,
                course_name=course.name,
                viva_opens_at=assignment.viva_opens_at,
                viva_closes_at=closes_at,
            )
        )
        mailer.send(
            session,
            to=student.email,
            email=rendered,
            related_id=viva.id,
            course_id=course.id,
        )
    session.commit()
    logger.info("Opened %s vivas assignment_id=%s", len(opened), assignment.id)
    return OpenVivasResponse(opened=len(opened))


def active_generation_job(session: Session, assignment_id: uuid.UUID) -> Job | None:
    """The assignment's generation job while it is queued, running or failed (L5)."""
    job = latest_jobs_by_target(session, "generate", [assignment_id]).get(assignment_id)
    if job is None or job.status == "done":
        return None
    return job


def approved_student_counts(
    session: Session, assignment_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """Students in a team whose selection passes the approval gate, per
    assignment (the "questions approved" progress on L2 and L5)."""
    if not assignment_ids:
        return {}
    assignments = {
        a.id: a
        for a in session.scalars(select(Assignment).where(Assignment.id.in_(assignment_ids)))
    }
    members = session.execute(
        select(TeamMember.assignment_id, TeamMember.user_id).where(
            TeamMember.assignment_id.in_(assignment_ids)
        )
    ).all()
    in_team = {(assignment_id, user_id) for assignment_id, user_id in members}
    selected: dict[tuple[uuid.UUID, uuid.UUID], list[Question]] = {}
    for question in session.scalars(
        select(Question).where(
            Question.assignment_id.in_(assignment_ids), Question.status == "selected"
        )
    ):
        key = (question.assignment_id, question.user_id)
        if key in in_team:
            selected.setdefault(key, []).append(question)
    shorts = {
        (assignment_id, user_id): short
        for assignment_id, user_id, short in session.execute(
            select(
                Accommodation.assignment_id,
                Accommodation.user_id,
                Accommodation.short_viva_questions,
            ).where(Accommodation.assignment_id.in_(assignment_ids))
        )
    }
    counts: dict[uuid.UUID, int] = {}
    mixes = {assignment_id: _mix(a) for assignment_id, a in assignments.items()}
    for (assignment_id, user_id), questions in selected.items():
        if is_approved(questions, mixes[assignment_id], shorts.get((assignment_id, user_id))):
            counts[assignment_id] = counts.get(assignment_id, 0) + 1
    return counts
