"""Viva review for staff: the Vivas list (L10), the review page (L11), the
decision (M16) and marking a transcript "not accurate".

Lecturers and tutors of the course may use all of it (M1); anyone else gets
not_found. Scores (M15), viva flags (M14), reset (M20) and continue (S18) wait
for their tables and routes: until then scores and averages are empty, only
analysis flags (M4) are listed, and nothing can be reset or continued
(docs/fix-later.md).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from vivacode.audit import write_audit
from vivacode.errors import AppError
from vivacode.models import (
    Accommodation,
    AnalysisFlag,
    Assignment,
    Course,
    CourseMember,
    Decision,
    Question,
    Repository,
    RepositoryFile,
    Team,
    TeamMember,
    Turn,
    User,
    VivaSession,
)
from vivacode.schemas.reviews import (
    AssignmentRef,
    Attempt,
    CourseCodeRef,
    DecisionOut,
    DecisionRequest,
    DecisionSaved,
    FlagCounts,
    LiveCounts,
    Paused,
    Position,
    ResetInfo,
    ReviewCode,
    ReviewFlag,
    ReviewQuestion,
    ReviewTurn,
    StudentRef,
    TurnChange,
    TurnOut,
    VivaList,
    VivaReview,
    VivaRow,
    VivaRowStatus,
)
from vivacode.services.assignments import get_assignment
from vivacode.services.courses import require_course_access
from vivacode.services.turns import audio_url
from vivacode.services.vivas import grace_deadline_for_viva, open_prompt_turn
from vivacode.viva import state_machine

# How each stored state shows on L10 and L11 (design section 13, L10).
STATUS_BY_STATE: dict[str, VivaRowStatus] = {
    "not_open": "not_started",
    "ready": "not_started",
    "consent": "not_started",
    "mic_check": "not_started",
    "declined": "declined",
    "waiting": "waiting",
    "question_shown": "in_progress",
    "thinking": "in_progress",
    "recording": "in_progress",
    "transcribing": "in_progress",
    "deciding": "in_progress",
    "interrupted": "interrupted",
    "paused": "paused",
    # Finished and being scored: the student has submitted.
    "scoring": "submitted",
    "submitted": "submitted",
    "reviewed": "reviewed",
    "expired": "expired",
    "cancelled": "cancelled",
    # An old attempt after a reset; the list shows the newest attempt instead.
    "reset": "cancelled",
}
# A decision can be recorded once the viva is submitted, and changed after.
DECIDABLE_STATES: frozenset[str] = frozenset({"submitted", "reviewed"})
CODE_CONTEXT_LINES = 3
FORMER_STAFF = "A former staff member"
# Analysis flags shown on L11 for the code in the viva (M4), and how much they matter.
_ANALYSIS_FLAGS: dict[str, tuple[str, str]] = {
    "commit_mismatch": ("review", "Commit author mismatch"),
    "late_push": ("info", "Pushed after the deadline"),
}


def _not_found() -> AppError:
    return AppError("not_found", "Not found.")


def _status(viva: VivaSession | None) -> VivaRowStatus:
    return STATUS_BY_STATE.get(viva.state, "not_started") if viva is not None else "not_started"


def _duration(viva: VivaSession) -> int | None:
    if viva.started_at is None or viva.finished_at is None:
        return None
    return max(0, round((viva.finished_at - viva.started_at).total_seconds()))


def _paused(viva: VivaSession) -> Paused | None:
    if viva.state != "paused" or viva.paused_reason is None:
        return None
    return Paused(reason=viva.paused_reason, question=viva.current_question)  # type: ignore[arg-type]


def _names(session: Session, user_ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    ids = {user_id for user_id in user_ids if user_id is not None}
    if not ids:
        return {}
    return dict(session.execute(select(User.id, User.display_name).where(User.id.in_(ids))).all())


# The list (L10) -------------------------------------------------------------------------------


def _latest_decisions(
    session: Session, viva_ids: list[uuid.UUID]
) -> dict[uuid.UUID, tuple[Decision, int]]:
    """Each viva's current decision and how many have been saved (its version)."""
    if not viva_ids:
        return {}
    result: dict[uuid.UUID, tuple[Decision, int]] = {}
    for decision in session.scalars(
        select(Decision)
        .where(Decision.session_id.in_(viva_ids))
        .order_by(Decision.session_id, Decision.decided_at.asc(), Decision.created_at.asc())
    ):
        count = result[decision.session_id][1] + 1 if decision.session_id in result else 1
        result[decision.session_id] = (decision, count)
    return result


def _rows(session: Session, assignment: Assignment, course: Course) -> list[VivaRow]:
    """Every student of the assignment: in a team, or with a viva of it."""
    teams = dict(
        session.execute(
            select(TeamMember.user_id, Team.name)
            .join(Team, Team.id == TeamMember.team_id)
            .where(TeamMember.assignment_id == assignment.id)
        ).all()
    )
    latest: dict[uuid.UUID, VivaSession] = {}
    for viva in session.scalars(
        select(VivaSession)
        .where(VivaSession.assignment_id == assignment.id)
        .order_by(VivaSession.user_id, VivaSession.attempt.asc())
    ):
        latest[viva.user_id] = viva
    student_ids = set(teams) | set(latest)
    if not student_ids:
        return []
    students = session.execute(
        select(User.id, User.display_name)
        .join(CourseMember, CourseMember.user_id == User.id)
        .where(
            CourseMember.course_id == course.id,
            CourseMember.role == "student",
            User.id.in_(student_ids),
        )
        .order_by(func.lower(User.display_name), User.email)
    ).all()
    decisions = _latest_decisions(session, [viva.id for viva in latest.values()])

    rows: list[VivaRow] = []
    for student_id, name in students:
        viva = latest.get(student_id)
        decision = decisions.get(viva.id) if viva is not None else None
        rows.append(
            VivaRow(
                id=viva.id if viva is not None else None,
                student=StudentRef(id=student_id, name=name),
                team=teams.get(student_id),
                status=_status(viva),
                attempt=viva.attempt if viva is not None else 1,
                started_at=viva.started_at if viva is not None else None,
                duration_seconds=_duration(viva) if viva is not None else None,
                # Placeholders until the Score and Flag tables exist (docs/fix-later.md).
                averages=None,
                flags=FlagCounts(review=0, info=0),
                decision=decision[0].outcome if decision is not None else None,  # type: ignore[arg-type]
                paused=_paused(viva) if viva is not None else None,
                can_reset=False,
                can_continue=viva is not None and viva.state == "paused",
            )
        )
    return rows


def list_vivas(session: Session, user: User, assignment_id: uuid.UUID) -> VivaList:
    """GET /assignments/{id}/vivas: each student's latest viva and the live counts (L10)."""
    assignment, course, _ = get_assignment(session, user, assignment_id, "read")
    rows = _rows(session, assignment, course)
    return VivaList(
        items=rows,
        live=LiveCounts(
            in_progress=sum(1 for row in rows if row.status in ("in_progress", "interrupted")),
            waiting=sum(1 for row in rows if row.status == "waiting"),
            paused=sum(1 for row in rows if row.status == "paused"),
        ),
    )


# The review page (L11) -------------------------------------------------------------------------


def _viva_scope(
    session: Session, user: User, viva_id: uuid.UUID, *, for_update: bool = False
) -> tuple[VivaSession, Assignment, Course]:
    """An assignment viva (never a practice one) whose course the user is staff of."""
    viva = session.get(VivaSession, viva_id, with_for_update=for_update)
    if viva is None or viva.assignment_id is None:
        raise _not_found()
    assignment = session.get(Assignment, viva.assignment_id)
    course = session.get(Course, assignment.course_id) if assignment is not None else None
    course, _ = require_course_access(session, user, course, "read")
    assert assignment is not None
    return viva, assignment, course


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


def _file_contents(
    session: Session, repository_ids: list[uuid.UUID], paths: set[str]
) -> dict[str, str]:
    if not repository_ids or not paths:
        return {}
    contents: dict[str, str] = {}
    for path, content in session.execute(
        select(RepositoryFile.file_path, RepositoryFile.content).where(
            RepositoryFile.repository_id.in_(repository_ids),
            RepositoryFile.file_path.in_(paths),
            RepositoryFile.content.is_not(None),
        )
    ):
        contents.setdefault(path, content)
    return contents


def _code(question: Question | None, contents: dict[str, str]) -> ReviewCode:
    """The cited lines with a few lines either side, or just the snippet."""
    if question is None:
        return ReviewCode(path="", first_line=1, text="")
    content = contents.get(question.file_path)
    if content is None:
        return ReviewCode(
            path=question.file_path, first_line=question.start_line, text=question.snippet
        )
    lines = content.splitlines()
    first = max(1, question.start_line - CODE_CONTEXT_LINES)
    last = min(len(lines), question.end_line + CODE_CONTEXT_LINES)
    return ReviewCode(
        path=question.file_path, first_line=first, text="\n".join(lines[first - 1 : last])
    )


def _seconds_into(viva: VivaSession, at: datetime | None) -> float:
    if viva.started_at is None or at is None:
        return 0.0
    return max(0.0, round((at - viva.started_at).total_seconds(), 1))


def _questions(session: Session, viva: VivaSession, assignment: Assignment) -> list[ReviewQuestion]:
    """The questions asked, in order, each with its answers and follow-ups (L11)."""
    turns = list(
        session.scalars(select(Turn).where(Turn.session_id == viva.id).order_by(Turn.seq)).all()
    )
    question_ids = {turn.question_id for turn in turns if turn.question_id is not None}
    questions = (
        {q.id: q for q in session.scalars(select(Question).where(Question.id.in_(question_ids)))}
        if question_ids
        else {}
    )
    contents = _file_contents(
        session,
        _student_repository_ids(session, assignment.id, viva.user_id),
        {q.file_path for q in questions.values()},
    )
    by_id = {turn.id: turn for turn in turns}

    result: list[ReviewQuestion] = []
    for turn in turns:
        if turn.kind == "question":
            question = questions.get(turn.question_id) if turn.question_id else None
            result.append(
                ReviewQuestion(
                    index=len(result) + 1,
                    type=question.type if question is not None else "explain",  # type: ignore[arg-type]
                    text=turn.text or (question.text if question is not None else ""),
                    file_path=question.file_path if question is not None else "",
                    start_line=question.start_line if question is not None else 1,
                    end_line=question.end_line if question is not None else 1,
                    code=_code(question, contents),
                    turns=[],
                    # Placeholder until the Score table exists (docs/fix-later.md).
                    scores=[],
                )
            )
        elif turn.kind == "answer" and result:
            prompt = by_id.get(turn.reply_to_turn_id) if turn.reply_to_turn_id else None
            follow_up = prompt is not None and prompt.kind == "follow_up"
            started = turn.started_at or (prompt.shown_at if prompt is not None else None)
            result[-1].turns.append(
                ReviewTurn(
                    id=turn.id,
                    kind="follow_up" if follow_up else "answer",
                    question=(prompt.text or "") if follow_up and prompt is not None else None,
                    offset_seconds=_seconds_into(viva, started),
                    audio_seconds=float(turn.audio_seconds or 0),
                    audio_url=audio_url(turn.id) if turn.audio_key else None,
                    # Text Whisper invents for a silent clip is never shown (design section 10).
                    transcript="" if turn.silent else (turn.text or ""),
                    not_accurate=turn.transcript_marked_inaccurate,
                )
            )
    return result


def _analysis_flags(
    session: Session,
    viva: VivaSession,
    assignment: Assignment,
    questions: list[ReviewQuestion],
) -> list[ReviewFlag]:
    """Commit mismatches and late pushes (M4) on the student's work or the code asked about."""
    repository_ids = _student_repository_ids(session, assignment.id, viva.user_id)
    if not repository_ids:
        return []
    paths = {q.file_path for q in questions if q.file_path}
    flags = session.scalars(
        select(AnalysisFlag)
        .where(
            AnalysisFlag.repository_id.in_(repository_ids),
            AnalysisFlag.type.in_(_ANALYSIS_FLAGS),
        )
        .order_by(AnalysisFlag.type, AnalysisFlag.file_path, AnalysisFlag.line)
    ).all()
    result: list[ReviewFlag] = []
    for flag in flags:
        if flag.user_id != viva.user_id and flag.file_path not in paths:
            continue
        kind, title = _ANALYSIS_FLAGS[flag.type]
        question = next(
            (
                q.index
                for q in questions
                if q.file_path == flag.file_path
                and (flag.line is None or q.start_line <= flag.line <= q.end_line)
            ),
            None,
        )
        result.append(
            ReviewFlag(
                id=flag.id,
                kind=kind,  # type: ignore[arg-type]
                title=title,
                description=flag.detail,
                question=question,
                at_seconds=None,
            )
        )
    result.sort(key=lambda flag: flag.kind != "review")
    return result


def _attempts(session: Session, viva: VivaSession) -> list[Attempt]:
    vivas = list(
        session.scalars(
            select(VivaSession)
            .where(
                VivaSession.assignment_id == viva.assignment_id,
                VivaSession.user_id == viva.user_id,
            )
            .order_by(VivaSession.attempt.desc())
        ).all()
    )
    names = _names(session, (v.reset_by for v in vivas))
    return [
        Attempt(
            id=v.id,
            number=v.attempt,
            started_at=v.started_at,
            reset=ResetInfo(
                type=v.reset_type,  # type: ignore[arg-type]
                note=v.reset_reason or "",
                by=names.get(v.reset_by, FORMER_STAFF) if v.reset_by else FORMER_STAFF,
            )
            if v.reset_type is not None
            else None,
        )
        for v in vivas
    ]


def _decision_out(session: Session, decision: Decision) -> DecisionOut:
    names = _names(session, [decision.reviewer_id])
    return DecisionOut(
        value=decision.outcome,  # type: ignore[arg-type]
        note=decision.note or "",
        by=names.get(decision.reviewer_id, FORMER_STAFF) if decision.reviewer_id else FORMER_STAFF,
        at=decision.decided_at,
    )


def _position(rows: list[VivaRow], viva_id: uuid.UUID) -> Position:
    ids = [row.id for row in rows if row.id is not None]
    if viva_id not in ids:
        # An older attempt: it isn't on the list, which shows the newest one.
        return Position(index=0, total=len(ids), previous_id=None, next_id=None)
    index = ids.index(viva_id)
    return Position(
        index=index + 1,
        total=len(ids),
        previous_id=ids[index - 1] if index > 0 else None,
        next_id=ids[index + 1] if index + 1 < len(ids) else None,
    )


def get_review(session: Session, user: User, viva_id: uuid.UUID) -> VivaReview:
    """GET /vivas/{id}/review: transcript, audio links, code, flags, attempts and
    the decision (L11)."""
    viva, assignment, course = _viva_scope(session, user, viva_id)
    student = session.get(User, viva.user_id)
    if student is None:
        raise _not_found()
    team = session.scalar(
        select(Team.name)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .where(TeamMember.assignment_id == assignment.id, TeamMember.user_id == student.id)
    )
    questions = _questions(session, viva, assignment)
    current = _latest_decisions(session, [viva.id]).get(viva.id)
    return VivaReview(
        id=viva.id,
        student=StudentRef(id=student.id, name=student.display_name),
        team=team,
        assignment=AssignmentRef(id=assignment.id, title=assignment.title),
        course=CourseCodeRef(id=course.id, code=course.code),
        status=_status(viva),
        mode=viva.mode,  # type: ignore[arg-type]
        started_at=viva.started_at,
        duration_seconds=_duration(viva),
        averages=None,
        questions=questions,
        flags=_analysis_flags(session, viva, assignment, questions),
        attempts=_attempts(session, viva),
        decision=_decision_out(session, current[0]) if current is not None else None,
        version=current[1] if current is not None else 0,
        paused=_paused(viva),
        can_reset=False,
        can_continue=viva.state == "paused",
        position=_position(_rows(session, assignment, course), viva.id),
    )


# The decision (M16) ---------------------------------------------------------------------------


def save_decision(
    session: Session, user: User, viva_id: uuid.UUID, payload: DecisionRequest
) -> DecisionSaved:
    """POST /vivas/{id}/decision: record or change the decision on a submitted viva.

    `version` is how many decisions the reviewer's page had seen; when someone
    saved in between, the request gets conflict and the page reloads (design
    section 10, Two staff decide). A change adds a row and never edits one. The
    first decision moves the viva from submitted to reviewed.
    """
    viva, assignment, course = _viva_scope(session, user, viva_id, for_update=True)
    if viva.state not in DECIDABLE_STATES:
        raise AppError("conflict", "A decision can be recorded once the viva is submitted.")
    current = _latest_decisions(session, [viva.id]).get(viva.id)
    version = current[1] if current is not None else 0
    if payload.version != version:
        raise AppError(
            "conflict",
            "Someone else saved a decision on this viva. Reload to see it before you change it.",
        )

    decision = Decision(
        session_id=viva.id,
        reviewer_id=user.id,
        outcome=payload.decision,
        note=payload.note or None,
        based_on_id=current[0].id if current is not None else None,
        decided_at=datetime.now(UTC),
    )
    session.add(decision)
    previous_state = viva.state
    if viva.state == "submitted":
        state_machine.transition(viva, "reviewed")
    session.flush()
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="Decision",
        entity_id=decision.id,
        action="decide",
        before={
            "session_id": str(viva.id),
            "outcome": current[0].outcome if current is not None else None,
            "state": previous_state,
        },
        after={"session_id": str(viva.id), "outcome": decision.outcome, "state": viva.state},
    )
    result = DecisionSaved(decision=_decision_out(session, decision), version=version + 1)
    session.commit()
    return result


# Transcripts ----------------------------------------------------------------------------------


def change_turn(session: Session, user: User, turn_id: uuid.UUID, payload: TurnChange) -> TurnOut:
    """PATCH /turns/{id}: mark an answer's transcript "not accurate", or clear the mark (L11)."""
    turn = session.get(Turn, turn_id, with_for_update=True)
    if turn is None:
        raise _not_found()
    _, _, course = _viva_scope(session, user, turn.session_id)
    if turn.kind != "answer":
        raise AppError("conflict", "Only an answer's transcript can be marked.")
    if turn.transcript_marked_inaccurate != payload.not_accurate:
        turn.transcript_marked_inaccurate = payload.not_accurate
        write_audit(
            session,
            course_id=course.id,
            actor_id=user.id,
            entity="Turn",
            entity_id=turn.id,
            action="mark_not_accurate" if payload.not_accurate else "clear_not_accurate",
            before={"not_accurate": not payload.not_accurate},
            after={"not_accurate": payload.not_accurate},
        )
    result = TurnOut(id=turn.id, not_accurate=turn.transcript_marked_inaccurate)
    session.commit()
    return result


# Continue paused viva (PBI-33, design §10, §12) -----------------------------------------------


def continue_viva(
    session: Session,
    user: User,
    viva_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> None:
    """POST /vivas/{id}/continue: resume a paused viva with its remaining time.

    Lecturers and tutors of the course may call this (M1). Shifts any open
    non-expired turn's `answer_deadline` forward by `(continue_time - paused_at)`
    (capped at the viva grace deadline) and clears `paused_at` and `paused_reason`.
    Resets `interruptions` to 0 so the student gets three reloads again while
    recording the previous count in the audit row's `before` (design §10). Keeps
    `active_tab_token` unchanged so a tab that already attached while paused can
    call `/next` immediately without re-attaching (and if no tab attached while
    paused, `active_tab_token` remains None so the return `/attach` does not
    count as an interruption).
    """
    current_time = now or datetime.now(UTC)
    viva, assignment, course = _viva_scope(session, user, viva_id, for_update=True)
    if viva.state != "paused":
        raise AppError("conflict", "Only a paused viva can be continued.")

    accommodation = session.scalar(
        select(Accommodation).where(
            Accommodation.user_id == viva.user_id,
            Accommodation.assignment_id == assignment.id,
        )
    )
    viva_grace = grace_deadline_for_viva(session, viva, assignment, accommodation)
    if current_time >= viva_grace:
        raise AppError(
            "viva_window_closed",
            "This viva's grace period has ended. Reset it with a new deadline instead.",
        )

    open_prompt = open_prompt_turn(session, viva.id)
    has_any_turn = (
        open_prompt is not None
        or session.scalar(select(Turn.id).where(Turn.session_id == viva.id).limit(1)) is not None
    )
    if open_prompt is not None:
        target_state = "interrupted"
    elif has_any_turn:
        target_state = "deciding"
    else:
        target_state = "interrupted"

    previous_reason = viva.paused_reason
    previous_paused_at = viva.paused_at
    previous_interruptions = viva.interruptions

    if (
        open_prompt is not None
        and previous_paused_at is not None
        and open_prompt.answer_deadline is not None
        and open_prompt.answer_deadline > previous_paused_at
    ):
        pause_delta = max(timedelta(0), current_time - previous_paused_at)
        open_prompt.answer_deadline = min(
            open_prompt.answer_deadline + pause_delta,
            viva_grace,
        )

    state_machine.transition(viva, target_state)
    viva.paused_reason = None
    viva.paused_at = None
    viva.interruptions = 0

    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="VivaSession",
        entity_id=viva.id,
        action="continue",
        before={
            "state": "paused",
            "paused_reason": previous_reason,
            "paused_at": previous_paused_at.isoformat() if previous_paused_at else None,
            "interruptions": previous_interruptions,
        },
        after={"state": viva.state, "interruptions": 0},
    )
    session.commit()
