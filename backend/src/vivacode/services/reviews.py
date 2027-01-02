"""Viva review for staff: the Vivas list (L10), the review page (L11), score
overrides (M15), the decision (M16), marking a transcript "not accurate" or a
flag "not useful", continuing a paused viva, and resetting a viva (M20).

Lecturers and tutors of the course may use all of it (M1); anyone else gets
not_found.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from vivacode.audit import write_audit
from vivacode.email import Mailer, templates
from vivacode.errors import AppError
from vivacode.models import (
    Accommodation,
    AnalysisFlag,
    Appeal,
    Assignment,
    Course,
    CourseMember,
    Decision,
    Flag,
    IntegrityEvent,
    Job,
    Question,
    Repository,
    RepositoryFile,
    Score,
    Team,
    TeamMember,
    Turn,
    User,
    VivaSession,
)
from vivacode.schemas.assignments import AssignmentSettings
from vivacode.schemas.reviews import (
    AppealReply,
    AssignmentRef,
    Attempt,
    Averages,
    CourseCodeRef,
    DecisionOut,
    DecisionRequest,
    DecisionSaved,
    FlagChange,
    FlagCounts,
    FlagOut,
    LiveCounts,
    Override,
    Paused,
    Position,
    ResetInfo,
    ResetVivaOut,
    ResetVivaRequest,
    ReviewAppeal,
    ReviewCode,
    ReviewFlag,
    ReviewQuestion,
    ReviewScore,
    ReviewTurn,
    ScoreOverrideRequest,
    StudentRef,
    TechnicalProblem,
    TurnChange,
    TurnOut,
    VivaList,
    VivaReview,
    VivaRow,
    VivaRowStatus,
)
from vivacode.scoring.scorer import AUDIO_REVIEW_TEXT, CRITERIA, LEVEL_TEXT, UNSCORED_TEXT
from vivacode.services.assignments import get_assignment
from vivacode.services.courses import require_course_access
from vivacode.services.question_approval import is_approved
from vivacode.services.questions import clear_approval, is_seen
from vivacode.services.turns import audio_url
from vivacode.services.viva_queue import reconcile_queue
from vivacode.services.vivas import grace_deadline_for_viva, open_prompt_turn
from vivacode.viva import state_machine
from vivacode.viva.deadlines import default_reset_close

_ACTIVE_SCORE_JOB_STATUSES: tuple[str, ...] = ("queued", "running")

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
# A score can be overridden, and a decision recorded, once the viva is submitted
# (so it has been scored); both can be changed after.
DECIDABLE_STATES: frozenset[str] = frozenset({"submitted", "reviewed"})
CODE_CONTEXT_LINES = 3
FORMER_STAFF = "A former staff member"
# Analysis flags shown on L11 for the code in the viva (M4), and how much they matter.
_ANALYSIS_FLAGS: dict[str, tuple[str, str]] = {
    "commit_mismatch": ("review", "Commit author mismatch"),
    "late_push": ("info", "Pushed after the deadline"),
}
# What L11 calls each viva flag (design section 6, integrity signals). The Flag
# row holds its own severity and reason.
FLAG_TITLES: dict[str, str] = {
    "left_page": "Left the page",
    "slow_start": "Slow start",
    "long_pause": "Long pause",
    "no_answer": "No answer",
    "delay_pattern": "Pattern of delays",
    "left_fullscreen": "Left fullscreen",
    "second_tab": "Second tab or device",
    "repeated_reloads": "Repeated reloads",
    "line_miss": "Point-to-line miss",
    "short_answer": "Very short answer",
    "silent_audio": "Silent or noisy audio",
    "injection": "Prompt injection",
    "no_evidence": "Score without evidence",
    "low_confidence": "Low AI confidence",
    "big_gap": "Big gap between questions",
    "needs_audio_review": "Transcription failed",
    "second_voice": "Second voice",
    "incomplete": "Viva not finished",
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
    return Paused(
        reason=viva.paused_reason,  # type: ignore[arg-type]
        question=max(1, viva.current_question),
    )


def _technical_problems(session: Session, viva: VivaSession) -> list[TechnicalProblem]:
    """The student's reports (S18), oldest first: information for staff, never flags."""
    result: list[TechnicalProblem] = []
    for event in session.scalars(
        select(IntegrityEvent)
        .where(IntegrityEvent.session_id == viva.id, IntegrityEvent.type == "technical_problem")
        .order_by(IntegrityEvent.at)
    ):
        back_at = event.detail.get("back_at")
        result.append(
            TechnicalProblem(
                question=event.detail["question"],
                at_seconds=_seconds_into(viva, event.at),
                seconds_left=event.detail["seconds_left"],
                paused_seconds=max(
                    0, round((datetime.fromisoformat(back_at) - event.at).total_seconds())
                )
                if back_at is not None
                else None,
            )
        )
    return result


def _names(session: Session, user_ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    ids = {user_id for user_id in user_ids if user_id is not None}
    if not ids:
        return {}
    return dict(session.execute(select(User.id, User.display_name).where(User.id.in_(ids))).all())


# Scores (M15) ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class _CurrentScore:
    """One criterion of one question: the row that counts and the AI's own."""

    current: Score  # the newest row: the override if there is one
    ai: Score


# Keyed by question and criterion.
_Scores = dict[tuple[uuid.UUID, str], _CurrentScore]


def _current_scores(session: Session, viva_id: uuid.UUID) -> _Scores:
    """A viva's scores. Rows are never edited, so the newest one for a question
    and criterion counts (design section 11)."""
    newest: dict[tuple[uuid.UUID, str], Score] = {}
    ai: dict[tuple[uuid.UUID, str], Score] = {}
    for row in session.scalars(
        select(Score)
        .where(
            Score.session_id == viva_id,
            Score.question_id.is_not(None),
            Score.criterion.in_(CRITERIA),
        )
        .order_by(Score.created_at)
    ):
        assert row.question_id is not None
        key = (row.question_id, row.criterion)
        newest[key] = row
        if row.source == "ai":
            ai[key] = row
    return {key: _CurrentScore(current=newest[key], ai=ai_row) for key, ai_row in ai.items()}


def _averages(session: Session, viva_ids: list[uuid.UUID]) -> dict[uuid.UUID, Averages]:
    """Each scored viva's current scores averaged per criterion (M15), without the
    questions the AI didn't score (a 0 with no confidence) and nobody has yet. Worked out
    in the database: L10 asks for a whole class every few seconds."""
    if not viva_ids:
        return {}
    # The newest row per question and criterion, as in _current_scores().
    current = (
        select(Score.session_id, Score.criterion, Score.value, Score.source, Score.confidence)
        .distinct(Score.session_id, Score.question_id, Score.criterion)
        .where(
            Score.session_id.in_(viva_ids),
            Score.question_id.is_not(None),
            Score.criterion.in_(CRITERIA),
        )
        .order_by(Score.session_id, Score.question_id, Score.criterion, Score.created_at.desc())
        .subquery()
    )
    values: defaultdict[uuid.UUID, dict[str, float]] = defaultdict(dict)
    for viva_id, criterion, average in session.execute(
        select(current.c.session_id, current.c.criterion, func.avg(current.c.value))
        .where(or_(current.c.source == "human", current.c.confidence.is_not(None)))
        .group_by(current.c.session_id, current.c.criterion)
    ):
        values[viva_id][criterion] = float(average)
    return {
        viva_id: Averages(**averages)
        for viva_id, averages in values.items()
        if len(averages) == len(CRITERIA)
    }


def _review_score(
    criterion: str,
    score: _CurrentScore,
    names: dict[uuid.UUID, str],
    *,
    needs_audio_review: bool = False,
) -> ReviewScore:
    current, ai = score.current, score.ai
    overridden = None
    if current.source == "human":
        by = names.get(current.scored_by) if current.scored_by else None
        overridden = Override(by=by or FORMER_STAFF, note=current.note or "", at=current.created_at)
    level_text = LEVEL_TEXT[criterion][current.value]
    if current.source == "ai" and current.confidence is None:
        level_text = AUDIO_REVIEW_TEXT if needs_audio_review else UNSCORED_TEXT
    return ReviewScore(
        id=current.id,
        criterion=criterion,  # type: ignore[arg-type]
        score=current.value,
        ai_score=ai.value,
        level_text=level_text,
        confidence=ai.confidence,  # type: ignore[arg-type]
        quote=ai.evidence_quote,
        overridden=overridden,
    )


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


def _appeals(session: Session, viva_ids: list[uuid.UUID]) -> dict[uuid.UUID, Appeal]:
    """Each viva's appeal (S19), for those that have one."""
    if not viva_ids:
        return {}
    return {
        appeal.session_id: appeal
        for appeal in session.scalars(select(Appeal).where(Appeal.session_id.in_(viva_ids)))
    }


def _listed(
    session: Session, assignment: Assignment, course: Course
) -> tuple[list[tuple[uuid.UUID, str]], dict[uuid.UUID, str], dict[uuid.UUID, VivaSession]]:
    """Who is on the Vivas list: every student of the assignment in a team or
    with a viva of it. Returns their (id, name) in order, teams and latest vivas."""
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
        return [], teams, latest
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
    return [(student_id, name) for student_id, name in students], teams, latest


def _active_score_viva_ids(session: Session, viva_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Viva IDs that currently have a `queued` or `running` scoring job."""
    if not viva_ids:
        return set()
    return set(
        session.scalars(
            select(Job.target_id).where(
                Job.type == "score",
                Job.target_id.in_(viva_ids),
                Job.status.in_(_ACTIVE_SCORE_JOB_STATUSES),
            )
        ).all()
    )


def _can_reset(
    viva: VivaSession | None,
    active_score_ids: set[uuid.UUID],
    *,
    eligible: bool = True,
) -> bool:
    """True when staff can reset `viva` now (student still in course and team,
    state allowed by §10, and no running score job)."""
    if not eligible or viva is None or not state_machine.can_transition(viva.state, "reset"):
        return False
    return not (viva.state == "scoring" and viva.id in active_score_ids)


def _student_in_course_and_team(
    session: Session,
    course_id: uuid.UUID,
    assignment_id: uuid.UUID,
    student_id: uuid.UUID,
) -> bool:
    """True when `student_id` is still a student of `course_id` and in a team of `assignment_id`."""
    in_course = (
        session.scalar(
            select(CourseMember.id).where(
                CourseMember.course_id == course_id,
                CourseMember.user_id == student_id,
                CourseMember.role == "student",
            )
        )
        is not None
    )
    if not in_course:
        return False
    return (
        session.scalar(
            select(TeamMember.id).where(
                TeamMember.assignment_id == assignment_id,
                TeamMember.user_id == student_id,
            )
        )
        is not None
    )


def _rows(session: Session, assignment: Assignment, course: Course) -> list[VivaRow]:
    """The Vivas list's rows: each listed student's latest viva (L10)."""
    students, teams, latest = _listed(session, assignment, course)
    viva_ids = [viva.id for viva in latest.values()]
    decisions = _latest_decisions(session, viva_ids)
    appeals = _appeals(session, viva_ids)
    averages = _averages(session, viva_ids)
    flags = _flag_counts(session, assignment.id, list(latest.values()))
    scoring_ids = [viva.id for viva in latest.values() if viva.state == "scoring"]
    active_score_ids = _active_score_viva_ids(session, scoring_ids)

    rows: list[VivaRow] = []
    for student_id, name in students:
        viva = latest.get(student_id)
        decision = decisions.get(viva.id) if viva is not None else None
        appeal = appeals.get(viva.id) if viva is not None else None
        rows.append(
            VivaRow(
                id=viva.id if viva is not None else None,
                student=StudentRef(id=student_id, name=name),
                team=teams.get(student_id),
                status=_status(viva),
                attempt=viva.attempt if viva is not None else 1,
                started_at=viva.started_at if viva is not None else None,
                duration_seconds=_duration(viva) if viva is not None else None,
                averages=averages.get(viva.id) if viva is not None else None,
                flags=flags[viva.id] if viva is not None else FlagCounts(review=0, info=0),
                decision=decision[0].outcome if decision is not None else None,  # type: ignore[arg-type]
                appeal_waiting=appeal is not None and appeal.replied_at is None,
                paused=_paused(viva) if viva is not None else None,
                can_reset=_can_reset(viva, active_score_ids, eligible=student_id in teams),
                can_continue=viva is not None and viva.state == "paused",
            )
        )
    return rows


def _flagged_first(review_flags: int, started_at: datetime | None) -> tuple[bool, bool, float]:
    """Sort key for the Vivas list (S3), shared by L10 and by Previous and Next on L11:
    vivas with a review flag first, and in each group the latest start first, with those
    not started last. Sort a list already in name order, so that ties stay in it."""
    return (
        review_flags == 0,
        started_at is None,
        -started_at.timestamp() if started_at is not None else 0.0,
    )


def list_vivas(session: Session, user: User, assignment_id: uuid.UUID) -> VivaList:
    """GET /assignments/{id}/vivas: each student's latest viva, flagged ones first (S3),
    and the live counts (L10). The whole class: L10 filters and re-sorts it itself."""
    assignment, course, _ = get_assignment(session, user, assignment_id, "read")
    rows = _rows(session, assignment, course)
    rows.sort(key=lambda row: _flagged_first(row.flags.review, row.started_at))
    return VivaList(
        items=rows,
        live=LiveCounts(
            in_progress=sum(1 for row in rows if row.status in ("in_progress", "interrupted")),
            waiting=sum(1 for row in rows if row.status == "waiting"),
            paused=sum(1 for row in rows if row.status == "paused"),
        ),
    )


@dataclass(frozen=True)
class ExportedViva:
    """One row of the CSV export (S7): a student and one attempt, or no viva yet."""

    student_number: str | None
    name: str
    email: str
    team: str | None  # today's team, on every attempt
    viva: VivaSession | None
    status: str  # as on L10, but an attempt that was reset is "reset", not "cancelled"
    duration_seconds: int | None
    averages: Averages | None
    flags: FlagCounts
    decision: Decision | None
    decided_by: str | None
    appeal: Appeal | None


def vivas_for_export(
    session: Session, user: User, assignment_id: uuid.UUID
) -> tuple[Assignment, list[ExportedViva]]:
    """The students on the Vivas list with every attempt, not only the latest, worked out
    the way L10 does. By student name, then attempt."""
    assignment, course, _ = get_assignment(session, user, assignment_id, "read")
    students, teams, _ = _listed(session, assignment, course)
    details = {
        student_id: (number, email)
        for student_id, number, email in session.execute(
            select(User.id, CourseMember.student_number, User.email)
            .join(CourseMember, CourseMember.user_id == User.id)
            .where(CourseMember.course_id == course.id, CourseMember.role == "student")
        )
    }
    attempts: defaultdict[uuid.UUID, list[VivaSession]] = defaultdict(list)
    vivas = list(
        session.scalars(
            select(VivaSession)
            .where(VivaSession.assignment_id == assignment.id)
            .order_by(VivaSession.attempt)
        ).all()
    )
    for viva in vivas:
        attempts[viva.user_id].append(viva)
    viva_ids = [viva.id for viva in vivas]
    decisions = _latest_decisions(session, viva_ids)
    appeals = _appeals(session, viva_ids)
    reviewers = _names(session, (decision.reviewer_id for decision, _ in decisions.values()))
    averages = _averages(session, viva_ids)
    flags = _flag_counts(session, assignment.id, vivas)

    rows: list[ExportedViva] = []
    for student_id, name in students:
        number, email = details[student_id]
        for viva in attempts.get(student_id) or [None]:
            decision = decisions[viva.id][0] if viva is not None and viva.id in decisions else None
            by = reviewers.get(decision.reviewer_id) if decision and decision.reviewer_id else None
            rows.append(
                ExportedViva(
                    student_number=number,
                    name=name,
                    email=email,
                    team=teams.get(student_id),
                    viva=viva,
                    status="reset" if viva and viva.state == "reset" else _status(viva),
                    duration_seconds=_duration(viva) if viva is not None else None,
                    averages=averages.get(viva.id) if viva is not None else None,
                    flags=flags[viva.id] if viva is not None else FlagCounts(review=0, info=0),
                    decision=decision,
                    decided_by=(by or FORMER_STAFF) if decision is not None else None,
                    appeal=appeals.get(viva.id) if viva is not None else None,
                )
            )
    return assignment, rows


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


def _repository_ids(session: Session, assignment_id: uuid.UUID) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Each student's team repository in the assignment."""
    result: defaultdict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for student_id, repository_id in session.execute(
        select(TeamMember.user_id, Repository.id)
        .join(Repository, Repository.team_id == TeamMember.team_id)
        .where(TeamMember.assignment_id == assignment_id)
    ):
        result[student_id].append(repository_id)
    return dict(result)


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


def _turns(session: Session, viva_id: uuid.UUID) -> list[Turn]:
    return list(
        session.scalars(select(Turn).where(Turn.session_id == viva_id).order_by(Turn.seq)).all()
    )


def _asked(turns: list[Turn]) -> list[Turn]:
    """The question turns in order: a question's `index` on L11 is its place here, from 1."""
    return [turn for turn in turns if turn.kind == "question"]


def _questions(
    session: Session,
    viva: VivaSession,
    assignment: Assignment,
    turns: list[Turn],
    scores: _Scores,
) -> list[ReviewQuestion]:
    """The questions asked, in order, each with its answers, follow-ups and scores (L11)."""
    names = _names(session, (score.current.scored_by for score in scores.values()))
    question_ids = {turn.question_id for turn in turns if turn.question_id is not None}
    questions = (
        {q.id: q for q in session.scalars(select(Question).where(Question.id.in_(question_ids)))}
        if question_ids
        else {}
    )
    contents = _file_contents(
        session,
        _repository_ids(session, assignment.id).get(viva.user_id, []),
        {q.file_path for q in questions.values()},
    )
    by_id = {turn.id: turn for turn in turns}
    unheard = {turn.question_id for turn in turns if turn.needs_audio_review}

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
                    scores=[
                        _review_score(
                            criterion,
                            scores[(turn.question_id, criterion)],
                            names,
                            needs_audio_review=turn.question_id in unheard,
                        )
                        for criterion in CRITERIA
                        if turn.question_id is not None and (turn.question_id, criterion) in scores
                    ],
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


def _about_viva(flag: AnalysisFlag, student_id: uuid.UUID, paths: set[str]) -> bool:
    """Whether a flag of the student's own repository is on their work, the code
    they were asked about, or the repository as a whole."""
    return (
        flag.user_id == student_id
        or flag.file_path in paths
        or (flag.user_id is None and flag.file_path is None)
    )


def _analysis_flag_rows(session: Session, repository_ids: list[uuid.UUID]) -> list[AnalysisFlag]:
    if not repository_ids:
        return []
    return list(
        session.scalars(
            select(AnalysisFlag)
            .where(
                AnalysisFlag.repository_id.in_(repository_ids),
                AnalysisFlag.type.in_(_ANALYSIS_FLAGS),
            )
            .order_by(AnalysisFlag.type, AnalysisFlag.file_path, AnalysisFlag.line)
        ).all()
    )


def _analysis_flags(
    session: Session,
    viva: VivaSession,
    assignment: Assignment,
    questions: list[ReviewQuestion],
) -> list[ReviewFlag]:
    """Commit mismatches and late pushes (M4) on the student's work or the code asked about."""
    repository_ids = _repository_ids(session, assignment.id).get(viva.user_id, [])
    paths = {q.file_path for q in questions if q.file_path}
    result: list[ReviewFlag] = []
    for flag in _analysis_flag_rows(session, repository_ids):
        if not _about_viva(flag, viva.user_id, paths):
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
                not_useful=None,
            )
        )
    return result


def _viva_flags(session: Session, viva: VivaSession, turns: list[Turn]) -> list[ReviewFlag]:
    """The viva's own flags (M14, M15), each with its turn's question and time."""
    by_id = {turn.id: turn for turn in turns}
    indexes = {turn.question_id: index for index, turn in enumerate(_asked(turns), start=1)}
    indexes.pop(None, None)
    result: list[ReviewFlag] = []
    for flag in session.scalars(
        select(Flag).where(Flag.session_id == viva.id).order_by(Flag.created_at, Flag.id)
    ):
        turn = by_id.get(flag.turn_id) if flag.turn_id else None
        at: datetime | None = None
        if turn is not None:
            # An answer starts where its recording did, as in the transcript.
            prompt = by_id.get(turn.reply_to_turn_id) if turn.reply_to_turn_id else None
            at = turn.started_at or turn.shown_at or (prompt.shown_at if prompt else None)
        result.append(
            ReviewFlag(
                id=flag.id,
                kind=flag.severity,  # type: ignore[arg-type]
                title=FLAG_TITLES[flag.type],
                description=flag.reason,
                question=indexes.get(turn.question_id) if turn is not None else None,
                at_seconds=_seconds_into(viva, at) if at and viva.started_at else None,
                not_useful=flag.marked_not_useful,
            )
        )
    return result


def _flags(
    session: Session,
    viva: VivaSession,
    assignment: Assignment,
    turns: list[Turn],
    questions: list[ReviewQuestion],
) -> list[ReviewFlag]:
    """The viva's flags and the analysis flags: "review" first, then by their moment."""
    flags = _viva_flags(session, viva, turns)
    flags += _analysis_flags(session, viva, assignment, questions)
    flags.sort(key=lambda f: (f.kind != "review", f.at_seconds is None, f.at_seconds or 0.0))
    return flags


def _flag_counts(
    session: Session, assignment_id: uuid.UUID, vivas: list[VivaSession]
) -> dict[uuid.UUID, FlagCounts]:
    """How many flags still count on each viva (L10): its own, without those marked
    "not useful", and the analysis flags, which can't be marked."""
    viva_ids = [viva.id for viva in vivas]
    if not viva_ids:
        return {}
    counts = {viva_id: {"review": 0, "info": 0} for viva_id in viva_ids}
    for viva_id, severity, total in session.execute(
        select(Flag.session_id, Flag.severity, func.count())
        .where(Flag.session_id.in_(viva_ids), Flag.marked_not_useful.is_(False))
        .group_by(Flag.session_id, Flag.severity)
    ):
        counts[viva_id][severity] += total

    repositories = _repository_ids(session, assignment_id)
    by_repository: defaultdict[uuid.UUID, list[AnalysisFlag]] = defaultdict(list)
    for flag in _analysis_flag_rows(
        session, list({repository for ids in repositories.values() for repository in ids})
    ):
        by_repository[flag.repository_id].append(flag)
    if by_repository:
        paths: defaultdict[uuid.UUID, set[str]] = defaultdict(set)
        for viva_id, path in session.execute(
            select(Turn.session_id, Question.file_path)
            .join(Question, Question.id == Turn.question_id)
            .where(Turn.session_id.in_(viva_ids), Turn.kind == "question")
        ):
            paths[viva_id].add(path)
        for viva in vivas:
            for repository_id in repositories.get(viva.user_id, []):
                for flag in by_repository.get(repository_id, []):
                    if _about_viva(flag, viva.user_id, paths[viva.id]):
                        counts[viva.id][_ANALYSIS_FLAGS[flag.type][0]] += 1
    return {viva_id: FlagCounts(**count) for viva_id, count in counts.items()}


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


def _appeal_out(session: Session, appeal: Appeal) -> ReviewAppeal:
    reply = None
    if appeal.reply is not None and appeal.replied_at is not None:
        by = (
            _names(session, [appeal.replied_by]).get(appeal.replied_by)
            if appeal.replied_by
            else None
        )
        reply = AppealReply(text=appeal.reply, by=by or FORMER_STAFF, at=appeal.replied_at)
    return ReviewAppeal(id=appeal.id, text=appeal.text, sent_at=appeal.sent_at, reply=reply)


def _position(
    session: Session, assignment: Assignment, course: Course, viva_id: uuid.UUID
) -> Position:
    """The viva's place in the Vivas list's own order, whatever L10 was filtered by."""
    students, _, latest = _listed(session, assignment, course)
    vivas = [latest[student_id] for student_id, _ in students if student_id in latest]
    flags = _flag_counts(session, assignment.id, vivas)
    vivas.sort(key=lambda viva: _flagged_first(flags[viva.id].review, viva.started_at))
    ids = [viva.id for viva in vivas]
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
    """GET /vivas/{id}/review: transcript, audio links, code, scores, flags,
    attempts, the decision and the appeal (L11)."""
    viva, assignment, course = _viva_scope(session, user, viva_id)
    student = session.get(User, viva.user_id)
    if student is None:
        raise _not_found()
    team = session.scalar(
        select(Team.name)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .where(TeamMember.assignment_id == assignment.id, TeamMember.user_id == student.id)
    )
    turns = _turns(session, viva.id)
    scores = _current_scores(session, viva.id)
    questions = _questions(session, viva, assignment, turns, scores)
    current = _latest_decisions(session, [viva.id]).get(viva.id)
    appeal = _appeals(session, [viva.id]).get(viva.id)
    active_score_ids = (
        _active_score_viva_ids(session, [viva.id]) if viva.state == "scoring" else set()
    )
    reset_eligible = team is not None and (
        session.scalar(
            select(CourseMember.id).where(
                CourseMember.course_id == course.id,
                CourseMember.user_id == student.id,
                CourseMember.role == "student",
            )
        )
        is not None
    )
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
        averages=_averages(session, [viva.id]).get(viva.id),
        questions=questions,
        flags=_flags(session, viva, assignment, turns, questions),
        attempts=_attempts(session, viva),
        decision=_decision_out(session, current[0]) if current is not None else None,
        version=current[1] if current is not None else 0,
        appeal=_appeal_out(session, appeal) if appeal is not None else None,
        paused=_paused(viva),
        technical_problems=_technical_problems(session, viva),
        can_reset=_can_reset(viva, active_score_ids, eligible=reset_eligible),
        can_continue=viva.state == "paused",
        position=_position(session, assignment, course, viva.id),
    )


# Score overrides (M15, M16) -------------------------------------------------------------------


def override_score(
    session: Session, user: User, viva_id: uuid.UUID, payload: ScoreOverrideRequest
) -> ReviewScore:
    """POST /vivas/{id}/scores: a human score with its note, saved as a new row
    beside the AI's, and written to the audit log.

    `based_on_id` is the score the reviewer's page showed; when someone changed it
    in between, the request gets conflict, as an outdated decision does.
    """
    # The lock keeps two overrides of one viva in order.
    viva, _, course = _viva_scope(session, user, viva_id, for_update=True)
    if viva.state not in DECIDABLE_STATES:
        raise AppError("conflict", "A score can be changed once the viva is submitted.")
    asked = _asked(_turns(session, viva.id))
    if payload.question > len(asked):
        raise _not_found()
    question_id = asked[payload.question - 1].question_id
    scores = _current_scores(session, viva.id)
    previous = scores.get((question_id, payload.criterion)) if question_id else None
    if previous is None:
        raise AppError("conflict", "This question has no score to change.")
    if payload.based_on_id != previous.current.id:
        raise AppError(
            "conflict",
            "Someone else changed this score. Check their change before you save yours.",
        )

    row = Score(
        session_id=viva.id,
        question_id=question_id,
        criterion=payload.criterion,
        value=payload.score,
        source="human",
        note=payload.note,
        scored_by=user.id,
        # The newest row counts, so this one must be later than the row it
        # replaces even on a coarse clock, or one that has stepped back.
        created_at=max(datetime.now(UTC), previous.current.created_at + timedelta(microseconds=1)),
    )
    session.add(row)
    session.flush()
    # The note is staff text: it stays on the Score row, out of the audit log.
    target = {
        "session_id": str(viva.id),
        "question_id": str(question_id),
        "criterion": payload.criterion,
    }
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="Score",
        entity_id=row.id,
        action="override",
        # An AI score with no confidence was not scored, so its value 0 means nothing.
        before=target
        | {
            "value": previous.current.value,
            "source": previous.current.source,
            "confidence": previous.current.confidence,
        },
        after=target | {"value": row.value, "source": row.source},
    )
    result = _review_score(
        payload.criterion,
        _CurrentScore(current=row, ai=previous.ai),
        {user.id: user.display_name},
    )
    session.commit()
    return result


# The decision (M16) ---------------------------------------------------------------------------


def save_decision(
    session: Session, mailer: Mailer, user: User, viva_id: uuid.UUID, payload: DecisionRequest
) -> DecisionSaved:
    """POST /vivas/{id}/decision: record or change the decision on a submitted viva.

    `version` is how many decisions the reviewer's page had seen; when someone
    saved in between, the request gets conflict and the page reloads (design
    section 10, Two staff decide). A change adds a row and never edits one. The
    first decision moves the viva from submitted to reviewed.

    The student is emailed about the first decision and a new outcome, not when only
    the staff note changes.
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
    outcome_changed = current is None or current[0].outcome != decision.outcome
    session.commit()

    # Sent after commit: a failed email never undoes the decision.
    if outcome_changed:
        # Someone who has left the course can't open the result, so they get no email.
        student = session.scalar(
            select(User)
            .join(CourseMember, CourseMember.user_id == User.id)
            .where(
                User.id == viva.user_id,
                CourseMember.course_id == course.id,
                CourseMember.role == "student",
            )
        )
        if student is not None:
            mailer.send(
                session,
                to=student.email,
                email=templates.decision_ready(
                    frontend_url=mailer.frontend_url,
                    student_name=student.display_name,
                    assignment_title=assignment.title,
                    course_name=course.name,
                    changed=current is not None,
                ),
                related_id=viva.id,
                course_id=course.id,
            )
            session.commit()
    return result


# Transcripts ----------------------------------------------------------------------------------


def _require_not_reset(viva: VivaSession) -> None:
    """A reset attempt stays read-only (design section 10)."""
    if viva.state == "reset":
        raise AppError("conflict", "This attempt was reset, so it can't be changed.")


def change_turn(session: Session, user: User, turn_id: uuid.UUID, payload: TurnChange) -> TurnOut:
    """PATCH /turns/{id}: mark an answer's transcript "not accurate", or clear the mark (L11)."""
    turn = session.get(Turn, turn_id, with_for_update=True)
    if turn is None:
        raise _not_found()
    viva, _, course = _viva_scope(session, user, turn.session_id)
    _require_not_reset(viva)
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


# Flags ----------------------------------------------------------------------------------------


def change_flag(session: Session, user: User, flag_id: uuid.UUID, payload: FlagChange) -> FlagOut:
    """PATCH /flags/{id}: mark a viva flag "not useful", or clear the mark (L11).
    A marked flag stays listed on L11 but no longer counts on L10 or L11."""
    flag = session.get(Flag, flag_id, with_for_update=True)
    if flag is None:
        raise _not_found()
    viva, _, course = _viva_scope(session, user, flag.session_id)
    _require_not_reset(viva)
    if flag.marked_not_useful != payload.not_useful:
        flag.marked_not_useful = payload.not_useful
        write_audit(
            session,
            course_id=course.id,
            actor_id=user.id,
            entity="Flag",
            entity_id=flag.id,
            action="mark_not_useful" if payload.not_useful else "clear_not_useful",
            before={"not_useful": not payload.not_useful},
            after={"not_useful": payload.not_useful},
        )
    result = FlagOut(id=flag.id, not_useful=flag.marked_not_useful)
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
    The student's first `/attach` after this adds the time until they were back.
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
    viva.interrupted_at = current_time if target_state == "interrupted" else None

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


# Reset viva (PBI-35, design §5 M20, §10, §12) -------------------------------------------------


def reset_viva(
    session: Session,
    mailer: Mailer,
    user: User,
    viva_id: uuid.UUID,
    payload: ResetVivaRequest,
    *,
    now: datetime | None = None,
) -> ResetVivaOut:
    """POST /vivas/{id}/reset: close this attempt as `reset` (read-only) and
    create a new attempt using unseen questions only (M20).

    Lecturers and tutors of the course may call this (M1). Locks Assignment
    (`FOR NO KEY UPDATE`) before VivaSession and Question rows in canonical
    order so concurrent resets serialize cleanly, queue slots are released
    safely, and in-flight `submit_answer()` FK checks cannot deadlock.

    Never auto-approves unapproved pool questions: opens Attempt N+1 in `ready`
    only when the student's already-approved, unseen questions still satisfy
    the approval gate; otherwise clears approval and leaves Attempt N+1 in
    `not_open` with `needs_questions=True` until staff select/top up, approve,
    and open it.
    """
    current_time = now or datetime.now(UTC)
    if payload.closes_at is not None and payload.closes_at.astimezone(UTC) <= current_time:
        raise AppError(
            "validation_error",
            "Invalid request.",
            fields={"closes_at": "Must be in the future."},
        )

    # Peek unlocked so unknown, practice, or other-course vivas return 404 without locking.
    peek = session.execute(
        select(VivaSession.user_id, VivaSession.assignment_id).where(VivaSession.id == viva_id)
    ).one_or_none()
    if peek is None or peek.assignment_id is None:
        raise _not_found()
    assignment_peek = session.get(Assignment, peek.assignment_id)
    if assignment_peek is None:
        raise _not_found()
    course_peek = session.get(Course, assignment_peek.course_id)
    require_course_access(session, user, course_peek, "read")

    # Canonical lock order: Assignment (FOR NO KEY UPDATE) -> VivaSession -> Question.
    assignment = session.scalar(
        select(Assignment)
        .where(Assignment.id == peek.assignment_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if assignment is None:
        raise _not_found()
    course, _ = require_course_access(
        session, user, session.get(Course, assignment.course_id), "read"
    )

    student_vivas = list(
        session.scalars(
            select(VivaSession)
            .where(
                VivaSession.assignment_id == assignment.id,
                VivaSession.user_id == peek.user_id,
                VivaSession.is_practice.is_(False),
            )
            .order_by(VivaSession.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    )
    viva = next((row for row in student_vivas if row.id == viva_id), None)
    if viva is None:
        session.rollback()
        raise _not_found()

    if not _student_in_course_and_team(session, course.id, assignment.id, viva.user_id):
        session.rollback()
        raise AppError(
            "conflict",
            "This student is no longer in the course or a team for this assignment.",
        )

    # Checked before the state, so staff learn that a colleague reset this viva first.
    highest_attempt = max(row.attempt for row in student_vivas)
    if viva.attempt < highest_attempt:
        session.rollback()
        raise AppError("conflict", "A newer attempt already exists for this student.")

    if not state_machine.can_transition(viva.state, "reset"):
        session.rollback()
        raise AppError("conflict", "This viva cannot be reset in its current state.")

    if viva.state == "scoring" and viva.id in _active_score_viva_ids(session, [viva.id]):
        session.rollback()
        raise AppError(
            "conflict",
            "This viva is currently being scored. Wait for scoring to finish before resetting it.",
        )

    questions = list(
        session.scalars(
            select(Question)
            .where(Question.assignment_id == assignment.id, Question.user_id == viva.user_id)
            .order_by(Question.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    )
    accommodation = session.scalar(
        select(Accommodation).where(
            Accommodation.user_id == viva.user_id,
            Accommodation.assignment_id == assignment.id,
        )
    )

    # Any question shown in any prior attempt must never be selected for the new attempt.
    prior_asked_ids = set(
        session.scalars(
            select(Turn.question_id).where(
                Turn.session_id.in_([row.id for row in student_vivas]),
                Turn.kind == "question",
                Turn.question_id.is_not(None),
            )
        ).all()
    )
    for question in questions:
        if question.id in prior_asked_ids and not is_seen(question):
            question.first_shown_at = current_time
        if is_seen(question) and question.status == "selected":
            question.status = "pool"
            question.approved_at = None

    mix = AssignmentSettings.model_validate(assignment.settings).question_mix.model_dump()
    short_viva_questions = accommodation.short_viva_questions if accommodation is not None else None
    unseen_questions = [q for q in questions if not is_seen(q)]
    already_approved_unseen = is_approved(unseen_questions, mix, short_viva_questions)

    if already_approved_unseen:
        needs_questions = False
        new_state = "ready"
    else:
        needs_questions = True
        new_state = "not_open"
        session.flush()
        clear_approval(session, assignment.id, viva.user_id)

    base_close = (
        accommodation.extended_until
        if accommodation is not None and accommodation.extended_until is not None
        else assignment.viva_closes_at
    )
    if payload.closes_at is not None:
        new_closes_at = payload.closes_at.astimezone(UTC)
        deadline_override: datetime | None = new_closes_at
    else:
        new_closes_at = default_reset_close(base_close, viva.deadline_override, now=current_time)
        # While questions are still needed the date stays open: `open_vivas()` works it
        # out again, so the 48 hours start when the new attempt opens.
        deadline_override = (
            None if needs_questions or new_closes_at == base_close else new_closes_at
        )

    previous_state = state_machine.transition(viva, "reset")
    viva.reset_type = payload.type
    viva.reset_reason = payload.note
    viva.reset_by = user.id
    viva.queue_position = None
    viva.interrupted_at = None
    viva.active_tab_token = None
    viva.paused_at = None
    viva.paused_reason = None

    new_viva = VivaSession(
        user_id=viva.user_id,
        assignment_id=assignment.id,
        attempt=viva.attempt + 1,
        state=new_state,
        deadline_override=deadline_override,
    )
    session.add(new_viva)
    session.flush()

    reconcile_queue(session, assignment, now=current_time)

    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="VivaSession",
        entity_id=viva.id,
        action="reset",
        before={"state": previous_state},
        after={
            "state": "reset",
            "reason": payload.type,
            "new_session_id": str(new_viva.id),
            "new_attempt": new_viva.attempt,
            "new_state": new_viva.state,
            "closes_at": new_closes_at.isoformat(),
            "needs_questions": needs_questions,
        },
    )
    session.commit()

    # Send "Viva reopened" after commit only when the new attempt is open immediately.
    # Never include reset_reason, reset_by, or reset_type in the email.
    if not needs_questions:
        student = session.get(User, viva.user_id)
        if student is not None:
            mailer.send(
                session,
                to=student.email,
                email=templates.viva_reopened(
                    frontend_url=mailer.frontend_url,
                    student_name=student.display_name,
                    assignment_title=assignment.title,
                    course_name=course.name,
                    closes_at=new_closes_at,
                ),
                related_id=new_viva.id,
                course_id=course.id,
            )
            session.commit()

    return ResetVivaOut(
        id=new_viva.id,
        attempt=new_viva.attempt,
        closes_at=new_closes_at,
        needs_questions=needs_questions,
    )
