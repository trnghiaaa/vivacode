"""The student's own viva (design section 12, Viva student).

Week 6 has consent and declining consent (M9, ST2). Every state change goes
through viva/state_machine.py.
"""

import hashlib
import json
import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from vivacode.ai.prompts import load_prompt
from vivacode.ai.provider import ProviderError
from vivacode.ai.router import get_router
from vivacode.audit import write_audit
from vivacode.config import Settings
from vivacode.email import Mailer, templates
from vivacode.errors import AppError
from vivacode.models import (
    Accommodation,
    Assignment,
    Course,
    CourseMember,
    Flag,
    GitAlias,
    IntegrityEvent,
    Question,
    SurveyResponse,
    TeamMember,
    Turn,
    User,
    VivaSession,
)
from vivacode.models.vivas import MIC_CHECK_MAX_TRIES
from vivacode.schemas.assignments import AssignmentSettings
from vivacode.schemas.vivas import (
    ConsentRequest,
    MicCheckConfirmOut,
    MicCheckOut,
    MyVivaOut,
    MyVivaStatus,
    MyVivaTimings,
    NextTurnOut,
    ReopenedInfo,
    StudentVivaMicCheck,
    StudentVivaOut,
    StudentVivaReviewers,
    StudentVivaSubmitted,
    StudentVivaTimings,
    SurveyRequest,
    TranscriptSegmentOut,
    TurnCodeOut,
    TurnTimingOut,
    VivaAnswerOut,
    VivaConsent,
    VivaConsentOut,
    VivaCourseDetail,
    VivaEventsRequest,
    VivaNextOut,
    VivaQueueOut,
    VivaRefAssignment,
    VivaRefCourse,
    VivaStartOut,
    VivaTabOut,
)
from vivacode.services.assignments import assignment_max_extra_time_pct
from vivacode.services.audio import read_audio_upload
from vivacode.services.jobs import enqueue_job
from vivacode.services.question_approval import is_approved
from vivacode.services.viva_queue import (
    assignment_cap,
    count_active_slots,
    count_waiting,
    reconcile_queue,
)
from vivacode.storage import AudioStorage, StorageError, answer_audio_key
from vivacode.viva import deadlines, state_machine
from vivacode.viva import queue as viva_queue
from vivacode.viva.audio_length import measure_seconds
from vivacode.viva.consent import CONSENT_VERSION
from vivacode.viva.follow_up import FollowUpContext, decide_follow_up
from vivacode.viva.timing import (
    QUESTIONS_PER_VIVA,
    Timings,
    estimate,
    longest_viva_seconds,
    read_aloud_seconds,
    with_extra_time,
    word_count,
)
from vivacode.viva.transcription import build_outcome

logger = logging.getLogger(__name__)

# After 3 interruptions, the 4th pauses the viva for staff review (design §10, §11).
MAX_INTERRUPTIONS_BEFORE_PAUSE = 3
# Deduplicate server-logged second_tab events to at most one per session per minute.
SECOND_TAB_DEDUP_WINDOW = timedelta(minutes=1)
# Ignore a retried /attach within this window of the last server reload event so
# network retries after a lost response never double-count an interruption.
ATTACH_RETRY_DEDUP_WINDOW = timedelta(seconds=5)
_ATTACHABLE_STATES: frozenset[str] = frozenset(
    {
        state_machine.MIC_CHECK,
        "waiting",
        "question_shown",
        "thinking",
        "recording",
        "transcribing",
        "deciding",
        "interrupted",
        "paused",
    }
)


def _hash_tab_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def open_prompt_turn(session: Session, viva_id: uuid.UUID) -> Turn | None:
    """Return the latest unanswered question or follow-up turn for `viva_id`, if any."""
    turns = list(
        session.scalars(
            select(Turn).where(Turn.session_id == viva_id).order_by(Turn.seq.asc())
        ).all()
    )
    answered_ids = {
        t.reply_to_turn_id for t in turns if t.kind == "answer" and t.reply_to_turn_id is not None
    }
    return next(
        (
            t
            for t in reversed(turns)
            if t.kind in ("question", "follow_up") and t.id not in answered_ids
        ),
        None,
    )


def _require_tab_token(
    session: Session,
    viva: VivaSession,
    tab_token: str | None,
    *,
    now: datetime,
    log_second_tab: bool = True,
) -> None:
    """Verify X-Viva-Tab against `viva.active_tab_token` (design §10, §12, M14).

    A missing token or unattached viva gets 409 conflict without logging second_tab.
    A stale non-empty token on a started viva logs one server `second_tab` event per
    session per minute (with empty detail — never token-derived), commits it, and
    raises 409 conflict. `log_second_tab=False` skips the event, for a check that
    repeats one already passed in the same request.
    """
    if not tab_token or not tab_token.strip() or viva.active_tab_token is None:
        session.rollback()
        raise AppError("conflict", "Attach this tab before continuing the viva.")

    candidate_hash = _hash_tab_token(tab_token)
    if secrets.compare_digest(candidate_hash, viva.active_tab_token):
        return

    if log_second_tab and viva.started_at is not None:
        cutoff = now - SECOND_TAB_DEDUP_WINDOW
        recent_second_tab = bool(
            session.scalar(
                select(
                    exists().where(
                        IntegrityEvent.session_id == viva.id,
                        IntegrityEvent.type == "second_tab",
                        IntegrityEvent.at > cutoff,
                    )
                )
            )
        )
        if not recent_second_tab:
            open_prompt = open_prompt_turn(session, viva.id)
            session.add(
                IntegrityEvent(
                    session_id=viva.id,
                    turn_id=open_prompt.id if open_prompt is not None else None,
                    type="second_tab",
                    source="server",
                    at=now,
                    detail={},
                )
            )
            session.commit()
        else:
            session.rollback()
    else:
        session.rollback()
    raise AppError("conflict", "This viva is open in another tab or window.")


def _back_after_continue(
    session: Session, viva: VivaSession, viva_grace: datetime, *, now: datetime
) -> None:
    """The student is back for the first time since staff continued their paused viva.

    Continue gave the open question its remaining time from that moment; the time until
    the student came back is added too, up to the grace deadline, so closing the page
    during a pause costs nothing. Also notes the return on the technical problem report
    that paused it, for the length of the pause on L11.
    """
    open_prompt = open_prompt_turn(session, viva.id)
    continued_at = viva.interrupted_at
    if (
        open_prompt is not None
        and open_prompt.answer_deadline is not None
        and continued_at is not None
        and open_prompt.answer_deadline > continued_at
    ):
        open_prompt.answer_deadline = min(
            open_prompt.answer_deadline + max(timedelta(0), now - continued_at), viva_grace
        )
    report = session.scalar(
        select(IntegrityEvent)
        .where(IntegrityEvent.session_id == viva.id, IntegrityEvent.type == "technical_problem")
        .order_by(IntegrityEvent.at.desc())
        .limit(1)
    )
    if report is not None and "back_at" not in report.detail:
        report.detail = {**report.detail, "back_at": now.isoformat()}


def attach_tab(
    session: Session,
    user: User,
    viva_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> VivaTabOut:
    """POST /vivas/{id}/attach: bind this tab as the active one for the viva (M14).

    Re-attaching during an active turn state (when a tab token was already set and
    question 1 has been served) is the single authoritative reload/interruption
    counter. With no question open (during an AI outage, or while the next question is
    on its way) it only logs a `reload` event with `counted: false`: no clock is running,
    so nothing was interrupted. Otherwise it logs a server `reload` event, increments
    `interruptions`, moves to `interrupted` (setting `interrupted_at` for the 10-minute
    M19 slot hold), and pauses the viva on the 4th interruption (releasing its slot and
    reconciling the queue in the same transaction before returning 409 conflict). A
    second attach within
    `ATTACH_RETRY_DEDUP_WINDOW` of the last server reload event is treated as a
    network retry (issues a fresh token without counting twice). Attaching while
    `paused` issues a token without counting an interruption so `GET /next` can
    return `state: "paused"` and `paused_reason`. The first attach after staff continued
    a paused viva gives back the time until then (`_back_after_continue`).

    Locking: only the 4th (pausing) reload frees a concurrency slot and needs
    the `Assignment` lock (`FOR NO KEY UPDATE -> VivaSession`). Earlier reloads
    and non-pausing attaches lock only `VivaSession` so a student reloading
    during a slow transcription never blocks other students' `/start` requests;
    the locked count is re-checked in case another reload ran in between.
    """
    current_time = now or datetime.now(UTC)

    peek = session.execute(
        select(
            VivaSession.user_id,
            VivaSession.assignment_id,
            VivaSession.state,
            VivaSession.active_tab_token,
            VivaSession.interruptions,
        ).where(VivaSession.id == viva_id)
    ).one_or_none()
    if peek is None or peek.user_id != user.id:
        raise _not_found()
    if peek.assignment_id is None:
        raise AppError("conflict", "A practice viva doesn't use this step.")

    holding_assignment_lock = (
        peek.state in _ACTIVE_TURN_STATES
        and peek.active_tab_token is not None
        and peek.interruptions >= MAX_INTERRUPTIONS_BEFORE_PAUSE
    )

    while True:
        if holding_assignment_lock:
            viva, assignment, _ = _own_viva_with_assignment_lock(session, user, viva_id)
        else:
            viva, assignment, _ = _own_viva(session, user, viva_id, populate_existing=True)

        if viva.state not in _ATTACHABLE_STATES:
            session.rollback()
            raise AppError("conflict", "This viva cannot be attached in its current state.")

        accommodation = _accommodation_for(session, user.id, assignment.id)
        if viva.state == state_machine.MIC_CHECK:
            _check_window(viva, assignment, current_time, accommodation)
        else:
            viva_grace = grace_deadline_for_viva(session, viva, assignment, accommodation)
            if current_time >= viva_grace:
                session.rollback()
                raise AppError("viva_window_closed", "This viva's grace period has ended.")
            # Only a pause clears the token of a running viva.
            if viva.state in _ACTIVE_TURN_STATES and viva.active_tab_token is None:
                _back_after_continue(session, viva, viva_grace, now=current_time)

        # Before question 1 is served there is nothing to interrupt: a student given a place
        # (M19) while their waiting-room tab was closed or reloading loses no reload for it.
        is_active_reattach = (
            viva.state in _ACTIVE_TURN_STATES
            and viva.active_tab_token is not None
            and bool(session.scalar(select(exists().where(Turn.session_id == viva.id))))
        )
        if is_active_reattach:
            cutoff = current_time - ATTACH_RETRY_DEDUP_WINDOW
            recent_reload = bool(
                session.scalar(
                    select(
                        exists().where(
                            IntegrityEvent.session_id == viva.id,
                            IntegrityEvent.type == "reload",
                            IntegrityEvent.source == "server",
                            IntegrityEvent.at > cutoff,
                        )
                    )
                )
            )
            open_prompt = open_prompt_turn(session, viva.id)
            if not recent_reload and open_prompt is None:
                session.add(
                    IntegrityEvent(
                        session_id=viva.id,
                        type="reload",
                        source="server",
                        at=current_time,
                        detail={"counted": False},
                    )
                )
            elif not recent_reload:
                if (
                    viva.interruptions >= MAX_INTERRUPTIONS_BEFORE_PAUSE
                    and not holding_assignment_lock
                ):
                    # Another reload pushed interruptions to the pause threshold
                    # before we locked VivaSession. Drop VivaSession and re-lock
                    # Assignment -> VivaSession in canonical order.
                    session.rollback()
                    holding_assignment_lock = True
                    continue

                viva.interruptions += 1
                session.add(
                    IntegrityEvent(
                        session_id=viva.id,
                        turn_id=open_prompt.id,
                        type="reload",
                        source="server",
                        at=current_time,
                        detail={},
                    )
                )
                if viva.interruptions > MAX_INTERRUPTIONS_BEFORE_PAUSE:
                    state_machine.transition(viva, "paused")
                    viva.paused_reason = "interruptions"
                    viva.paused_at = current_time
                    viva.interrupted_at = None
                    viva.active_tab_token = None
                    reconcile_queue(session, assignment, now=current_time)
                    session.commit()
                    raise AppError(
                        "conflict",
                        "This viva is paused after too many interruptions. "
                        "Wait for your lecturer to continue or reset it.",
                    )
                if viva.state != "interrupted":
                    state_machine.transition(viva, "interrupted")
                viva.interrupted_at = current_time

        raw_token = secrets.token_urlsafe(32)
        viva.active_tab_token = _hash_tab_token(raw_token)
        session.commit()
        return VivaTabOut(tab_token=raw_token)


def _not_found() -> AppError:
    return AppError("not_found", "Not found.")


def _require_student_course_member(
    session: Session, course_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    is_member = session.scalar(
        select(
            exists().where(
                CourseMember.course_id == course_id,
                CourseMember.user_id == user_id,
                CourseMember.role == "student",
            )
        )
    )
    if not is_member:
        raise _not_found()


_AI_PAUSE_MESSAGE = (
    "The viva is paused for a moment while the AI reconnects. "
    "Your time is not running. Press Try again to continue."
)


def _own_viva_unlocked(
    session: Session, user: User, viva_id: uuid.UUID
) -> tuple[VivaSession, Assignment, Course]:
    """Load the student's own viva without taking a row lock."""
    viva = session.scalar(
        select(VivaSession)
        .where(VivaSession.id == viva_id)
        .execution_options(populate_existing=True)
    )
    if viva is None or viva.user_id != user.id:
        raise _not_found()
    if viva.assignment_id is None:
        raise AppError("conflict", "A practice viva doesn't use this step.")
    assignment = session.get(Assignment, viva.assignment_id)
    course = session.get(Course, assignment.course_id) if assignment is not None else None
    if assignment is None or course is None:
        raise _not_found()
    _require_student_course_member(session, course.id, user.id)
    return viva, assignment, course


def _own_viva_with_assignment_lock(
    session: Session, user: User, viva_id: uuid.UUID
) -> tuple[VivaSession, Assignment, Course]:
    """Lock Assignment then VivaSession in canonical order (prevents deadlocks).

    Reads `(user_id, assignment_id)` without locking first so unknown,
    other-student, or removed-student IDs return 404 without taking any lock.
    """
    viva_meta = session.execute(
        select(VivaSession.user_id, VivaSession.assignment_id).where(VivaSession.id == viva_id)
    ).one_or_none()
    if viva_meta is None or viva_meta.user_id != user.id:
        raise _not_found()
    if viva_meta.assignment_id is None:
        raise AppError("conflict", "A practice viva doesn't use this step.")

    assignment_course_id = session.scalar(
        select(Assignment.course_id).where(Assignment.id == viva_meta.assignment_id)
    )
    if assignment_course_id is None:
        raise _not_found()
    _require_student_course_member(session, assignment_course_id, user.id)

    # Use FOR NO KEY UPDATE (`key_share=True`) so Assignment locks still serialize
    # queue/cap operations against each other without blocking Postgres FK
    # `FOR KEY SHARE` checks when another transaction updates a VivaSession row.
    assignment = session.scalar(
        select(Assignment)
        .where(Assignment.id == viva_meta.assignment_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    viva = session.scalar(
        select(VivaSession)
        .where(VivaSession.id == viva_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    course = session.get(Course, assignment.course_id) if assignment is not None else None
    if (
        assignment is None
        or course is None
        or viva is None
        or viva.user_id != user.id
        or viva.assignment_id != assignment.id
    ):
        raise _not_found()
    _require_student_course_member(session, course.id, user.id)
    return viva, assignment, course


def _own_viva(
    session: Session,
    user: User,
    viva_id: uuid.UUID,
    *,
    populate_existing: bool = False,
) -> tuple[VivaSession, Assignment, Course]:
    """The student's own viva for an assignment, locked for this transaction.

    Someone else's viva answers not_found, like a missing one. Practice vivas
    (S1) have no assignment, so they never take this step.
    """
    stmt = select(VivaSession).where(VivaSession.id == viva_id).with_for_update()
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    viva = session.scalar(stmt)
    if viva is None or viva.user_id != user.id:
        raise _not_found()
    if viva.assignment_id is None:
        raise AppError("conflict", "A practice viva doesn't use this step.")
    assignment = session.get(Assignment, viva.assignment_id)
    course = session.get(Course, assignment.course_id) if assignment is not None else None
    if assignment is None or course is None:
        raise _not_found()
    _require_student_course_member(session, course.id, user.id)
    return viva, assignment, course


def effective_closes_at(
    viva: VivaSession | None,
    assignment: Assignment,
    accommodation: Accommodation | None,
) -> datetime:
    if viva is not None and viva.deadline_override is not None:
        return viva.deadline_override
    if accommodation is not None and accommodation.extended_until is not None:
        return accommodation.extended_until
    return assignment.viva_closes_at


def grace_deadline_for_viva(
    session: Session,
    viva: VivaSession,
    assignment: Assignment,
    accommodation: Accommodation | None,
    *,
    max_extra_time_pct: int | None = None,
) -> datetime:
    """Server grace deadline for a viva using the assignment's largest extra_time_pct (§6)."""
    closes_at = effective_closes_at(viva, assignment, accommodation)
    timings = Timings.from_settings(assignment.settings)
    assignment_max = (
        max_extra_time_pct
        if max_extra_time_pct is not None
        else assignment_max_extra_time_pct(session, assignment.id)
    )
    return deadlines.viva_grace_deadline(
        closes_at,
        timings,
        max_extra_time_pct=assignment_max,
    )


def close_turn_as_no_answer(
    session: Session,
    viva: VivaSession,
    prompt_turn: Turn,
    *,
    seq: int,
    now: datetime,
    reason: str | None = None,
) -> Turn:
    """Close an unanswered prompt turn as `no_answer` and log the server IntegrityEvent."""
    answer_turn = Turn(
        id=uuid.uuid4(),
        session_id=viva.id,
        question_id=prompt_turn.question_id,
        reply_to_turn_id=prompt_turn.id,
        seq=seq,
        kind="answer",
        text="",
        no_answer=True,
    )
    session.add(answer_turn)
    session.flush()
    detail: dict[str, object] = {"prompt_turn_id": str(prompt_turn.id)}
    if reason is not None:
        detail["reason"] = reason
    session.add(
        IntegrityEvent(
            session_id=viva.id,
            turn_id=answer_turn.id,
            type="no_answer",
            source="server",
            at=now,
            detail=detail,
        )
    )
    return answer_turn


def _check_window(
    viva: VivaSession,
    assignment: Assignment,
    now: datetime,
    accommodation: Accommodation | None = None,
) -> None:
    """Consent, mic check, and starting are only taken while this attempt's window
    is open: from viva_opens_at until deadline_override, extended_until, or viva_closes_at."""
    closes_at = effective_closes_at(viva, assignment, accommodation)
    if now < assignment.viva_opens_at:
        raise AppError("viva_window_closed", "This viva's window hasn't opened yet.")
    if now >= closes_at:
        raise AppError("viva_window_closed", "This viva's window has closed.")


_MY_VIVA_STATUS: dict[str, MyVivaStatus] = {
    "not_open": "not_open",
    "ready": "ready",
    "consent": "ready",
    "mic_check": "ready",
    "waiting": "waiting",
    "question_shown": "started",
    "thinking": "started",
    "recording": "started",
    "transcribing": "started",
    "deciding": "started",
    "interrupted": "interrupted",
    "paused": "paused",
    "scoring": "submitted",
    "submitted": "submitted",
    "reviewed": "reviewed",
    "expired": "expired",
    "declined": "declined",
}
_SUBMITTED_STATES: frozenset[str] = frozenset({"scoring", "submitted", "reviewed"})


def _accommodation_for(
    session: Session, user_id: uuid.UUID, assignment_id: uuid.UUID
) -> Accommodation | None:
    return session.scalar(
        select(Accommodation).where(
            Accommodation.user_id == user_id,
            Accommodation.assignment_id == assignment_id,
        )
    )


def _student_timings(
    assignment: Assignment, accommodation: Accommodation | None
) -> tuple[int, int, int, int, int, int]:
    """Return (questions, follow_ups_per_viva, thinking_s, answer_s, standard_m, longest_m)."""
    raw = Timings.from_settings(assignment.settings)
    extra_pct = accommodation.extra_time_pct if accommodation is not None else 0
    questions = (
        accommodation.short_viva_questions
        if accommodation is not None and accommodation.short_viva_questions is not None
        else QUESTIONS_PER_VIVA
    )
    est = estimate(raw, max_extra_time_pct=extra_pct)
    thinking_s = with_extra_time(raw.thinking_seconds, extra_pct)
    answer_s = with_extra_time(raw.answer_seconds, extra_pct)
    if extra_pct == 0 and questions == QUESTIONS_PER_VIVA:
        return (
            questions,
            raw.follow_ups_per_viva,
            thinking_s,
            answer_s,
            est.standard_minutes,
            est.longest_minutes,
        )
    # Scale longest and standard minutes when extra time or shorter viva applies.
    longest_s = (
        (longest_viva_seconds(raw, extra_time_pct=extra_pct) * questions) // QUESTIONS_PER_VIVA
        if questions != QUESTIONS_PER_VIVA
        else longest_viva_seconds(raw, extra_time_pct=extra_pct)
    )
    longest_m = -(-longest_s // 60)
    standard_s = -(-(longest_s * 5) // 8)
    standard_m = (standard_s + 30) // 60
    return questions, raw.follow_ups_per_viva, thinking_s, answer_s, standard_m, longest_m


def _reviewers(session: Session, course: Course) -> StudentVivaReviewers:
    owner = session.get(User, course.owner_id)
    lecturer_rows = session.execute(
        select(User.id, User.display_name)
        .join(CourseMember, CourseMember.user_id == User.id)
        .where(CourseMember.course_id == course.id, CourseMember.role == "lecturer")
        .order_by(func.lower(User.display_name), User.email)
    ).all()
    lecturers: list[str] = []
    seen_ids: set[uuid.UUID] = set()
    if owner is not None:
        lecturers.append(owner.display_name)
        seen_ids.add(owner.id)
    for uid, name in lecturer_rows:
        if uid not in seen_ids:
            lecturers.append(name)
            seen_ids.add(uid)
    has_tutors = bool(
        session.scalar(
            select(
                exists().where(
                    CourseMember.course_id == course.id,
                    CourseMember.role == "tutor",
                )
            )
        )
    )
    return StudentVivaReviewers(lecturers=lecturers, tutors=has_tutors)


def _submitted_summary(session: Session, viva: VivaSession) -> StudentVivaSubmitted | None:
    if viva.state not in _SUBMITTED_STATES:
        return None
    prompt_turns = dict(
        session.execute(
            select(Turn.id, Turn.kind).where(
                Turn.session_id == viva.id,
                Turn.kind.in_(("question", "follow_up")),
            )
        ).all()
    )
    reply_ids = session.scalars(
        select(Turn.reply_to_turn_id).where(
            Turn.session_id == viva.id,
            Turn.kind == "answer",
        )
    ).all()
    questions = 0
    follow_ups = 0
    for reply_to_id in reply_ids:
        parent_kind = prompt_turns.get(reply_to_id) if reply_to_id is not None else None
        if parent_kind == "follow_up":
            follow_ups += 1
        elif parent_kind == "question":
            questions += 1
    return StudentVivaSubmitted(
        at=viva.finished_at or viva.updated_at,
        questions=questions,
        follow_ups=follow_ups,
    )


def _build_student_viva_out(
    session: Session,
    settings: Settings,
    viva: VivaSession,
    assignment: Assignment,
    course: Course,
) -> StudentVivaOut:
    accommodation = _accommodation_for(session, viva.user_id, assignment.id)
    questions, follow_ups_per_viva, thinking_s, answer_s, standard_m, longest_m = _student_timings(
        assignment, accommodation
    )
    survey_sent = bool(session.scalar(select(exists().where(SurveyResponse.session_id == viva.id))))
    return StudentVivaOut(
        id=viva.id,
        state=viva.state,
        mode=viva.mode,  # type: ignore[arg-type]
        attempt=viva.attempt,
        assignment=VivaRefAssignment(id=assignment.id, title=assignment.title),
        course=VivaCourseDetail(
            id=course.id,
            code=course.code,
            name=course.name,
            retention_until=course.retention_until,
        ),
        closes_at=effective_closes_at(viva, assignment, accommodation),
        reviewers=_reviewers(session, course),
        vertex_ai=bool(settings.vertex_enabled),
        consent=VivaConsent(version=CONSENT_VERSION, given_at=viva.consent_at),
        mic_check=StudentVivaMicCheck(
            tries_left=MIC_CHECK_MAX_TRIES - viva.mic_check_tries,
            confirmed=viva.mic_check_confirmed_at is not None,
            last_transcript=viva.mic_check_transcript,
        ),
        mic_check_sentence=f"I am ready to start my viva for {assignment.title}.",
        submitted=_submitted_summary(session, viva),
        survey_sent=survey_sent,
        timings=StudentVivaTimings(
            questions=questions,
            follow_ups_per_viva=follow_ups_per_viva,
            thinking_seconds=thinking_s,
            answer_seconds=answer_s,
            standard_minutes=standard_m,
            longest_minutes=longest_m,
        ),
    )


def list_my_vivas(session: Session, user: User) -> list[MyVivaOut]:
    """GET /me/vivas: each assignment in the student's courses for Student home (ST1)."""
    rows = session.execute(
        select(Assignment, Course)
        .join(Course, Course.id == Assignment.course_id)
        .join(CourseMember, CourseMember.course_id == Course.id)
        .where(CourseMember.user_id == user.id, CourseMember.role == "student")
        .order_by(Assignment.viva_closes_at.asc(), Assignment.id.asc())
    ).all()
    if not rows:
        return []
    assignment_ids = [assignment.id for assignment, _ in rows]

    latest_viva: dict[uuid.UUID, VivaSession] = {}
    for viva in session.scalars(
        select(VivaSession)
        .where(
            VivaSession.user_id == user.id,
            VivaSession.assignment_id.in_(assignment_ids),
            VivaSession.is_practice.is_(False),
        )
        .order_by(VivaSession.assignment_id, VivaSession.attempt.asc())
    ):
        if viva.assignment_id is not None:
            latest_viva[viva.assignment_id] = viva

    accommodations: dict[uuid.UUID, Accommodation] = {
        acc.assignment_id: acc
        for acc in session.scalars(
            select(Accommodation).where(
                Accommodation.user_id == user.id,
                Accommodation.assignment_id.in_(assignment_ids),
            )
        )
    }

    result: list[MyVivaOut] = []
    for assignment, course in rows:
        viva = latest_viva.get(assignment.id)
        acc = accommodations.get(assignment.id)
        _, _, thinking_s, answer_s, standard_m, longest_m = _student_timings(assignment, acc)
        active_viva = viva if viva is not None and viva.state in _MY_VIVA_STATUS else None
        status: MyVivaStatus = (
            _MY_VIVA_STATUS[active_viva.state] if active_viva is not None else "not_open"
        )
        submitted_at = (
            active_viva.finished_at or active_viva.updated_at
            if active_viva is not None and active_viva.state in _SUBMITTED_STATES
            else None
        )
        reopened = (
            ReopenedInfo(attempt=active_viva.attempt, at=active_viva.created_at)
            if active_viva is not None and active_viva.attempt > 1
            else None
        )
        result.append(
            MyVivaOut(
                id=active_viva.id if active_viva is not None else None,
                assignment=VivaRefAssignment(id=assignment.id, title=assignment.title),
                course=VivaRefCourse(id=course.id, code=course.code, name=course.name),
                status=status,
                opens_at=assignment.viva_opens_at,
                closes_at=effective_closes_at(active_viva, assignment, acc),
                timings=MyVivaTimings(
                    thinking_seconds=thinking_s,
                    answer_seconds=answer_s,
                    standard_minutes=standard_m,
                    longest_minutes=longest_m,
                ),
                submitted_at=submitted_at,
                reopened=reopened,
            )
        )
    return result


def get_current_viva(
    session: Session, settings: Settings, user: User, assignment_id: uuid.UUID
) -> StudentVivaOut:
    """GET /vivas/current?assignment=: the student's current viva attempt for an assignment."""
    assignment = session.get(Assignment, assignment_id)
    course = session.get(Course, assignment.course_id) if assignment is not None else None
    if assignment is None or course is None:
        raise _not_found()
    _require_student_course_member(session, course.id, user.id)
    viva = session.scalar(
        select(VivaSession)
        .where(
            VivaSession.user_id == user.id,
            VivaSession.assignment_id == assignment.id,
            VivaSession.is_practice.is_(False),
        )
        .order_by(VivaSession.attempt.desc())
        .limit(1)
    )
    if viva is None:
        raise _not_found()
    return _build_student_viva_out(session, settings, viva, assignment, course)


def get_student_viva(
    session: Session, settings: Settings, user: User, viva_id: uuid.UUID
) -> StudentVivaOut:
    """GET /vivas/{id}: the student's own viva by ID (ST2 to ST5). Never scores or flags."""
    viva = session.get(VivaSession, viva_id)
    if viva is None or viva.user_id != user.id or viva.assignment_id is None:
        raise _not_found()
    assignment = session.get(Assignment, viva.assignment_id)
    course = session.get(Course, assignment.course_id) if assignment is not None else None
    if assignment is None or course is None:
        raise _not_found()
    _require_student_course_member(session, course.id, user.id)
    return _build_student_viva_out(session, settings, viva, assignment, course)


def start_viva(
    session: Session,
    user: User,
    viva_id: uuid.UUID,
    *,
    tab_token: str | None = None,
    now: datetime | None = None,
) -> VivaStartOut:
    """POST /vivas/{id}/start: start the viva or join the waiting room when the
    concurrency cap is full, store mode & started_at, and lock assignment timings
    on the first student start (M10, M13, M19)."""
    current_time = now or datetime.now(UTC)
    viva, assignment, _ = _own_viva_with_assignment_lock(session, user, viva_id)

    _require_tab_token(session, viva, tab_token, now=current_time)

    # Pressing Start again while already waiting keeps the same position (or promotes
    # if a place just opened) without re-queueing at the back.
    if viva.state == "waiting":
        accommodation = _accommodation_for(session, user.id, assignment.id)
        viva_grace = grace_deadline_for_viva(session, viva, assignment, accommodation)
        if current_time >= viva_grace:
            session.rollback()
            raise AppError("viva_window_closed", "This viva's grace period has ended.")
        reconcile_queue(session, assignment, now=current_time)
        if viva.state == "expired":
            session.commit()
            raise AppError("viva_window_closed", "This viva's grace period has ended.")
        session.commit()
        return VivaStartOut(
            id=viva.id,
            state=viva.state,  # type: ignore[arg-type]
            mode=viva.mode,  # type: ignore[arg-type]
            started_at=viva.started_at or current_time,
        )

    if viva.state != state_machine.MIC_CHECK or viva.consent_at is None:
        if viva.started_at is not None:
            raise AppError("conflict", "This viva has already started.")
        raise AppError("conflict", "Consent is required before starting the viva.")

    accommodation = _accommodation_for(session, user.id, assignment.id)
    _check_window(viva, assignment, current_time, accommodation)

    mode: str = "text" if (accommodation is not None and accommodation.text_mode) else "voice"
    if mode == "voice" and viva.mic_check_confirmed_at is None:
        raise AppError("conflict", "Complete and confirm the microphone check before starting.")

    _approved_questions(session, assignment, user.id, accommodation)

    # Promote already-waiting students into any newly opened slots first (strict FIFO).
    reconcile_queue(session, assignment, now=current_time)
    cap = assignment_cap(assignment)
    active_slots = count_active_slots(session, assignment.id, current_time)
    if viva_queue.available_slots(cap, active_slots) > 0:
        state_machine.transition(viva, "question_shown")
        viva.queue_position = None
    else:
        # Compute tail position before transitioning to `waiting` so `count_waiting`
        # does not flush and count this viva itself.
        next_pos = count_waiting(session, assignment.id) + 1
        state_machine.transition(viva, "waiting")
        viva.queue_position = next_pos

    viva.interrupted_at = None
    viva.mode = mode
    viva.started_at = current_time
    if assignment.settings_locked_at is None:
        assignment.settings_locked_at = current_time
    session.commit()
    logger.info("Viva started viva_id=%s state=%s mode=%s", viva.id, viva.state, mode)
    return VivaStartOut(
        id=viva.id,
        state=viva.state,  # type: ignore[arg-type]
        mode=mode,  # type: ignore[arg-type]
        started_at=current_time,
    )


def get_queue_status(
    session: Session,
    user: User,
    viva_id: uuid.UUID,
    *,
    tab_token: str | None = None,
    now: datetime | None = None,
) -> VivaQueueOut:
    """GET /vivas/{id}/queue: place in the waiting queue and estimated wait (M19).

    Reads without locking Assignment on every poll; locks and reconciles only
    when a concurrency slot is currently available. Returns `position=0` and
    `estimated_wait_seconds=0` once promoted to `question_shown` (guide §6.3).
    """
    current_time = now or datetime.now(UTC)
    viva, assignment, _ = _own_viva_unlocked(session, user, viva_id)
    _require_tab_token(session, viva, tab_token, now=current_time)

    if viva.state == "question_shown":
        return VivaQueueOut(position=0, estimated_wait_seconds=0)
    if viva.state != "waiting":
        raise AppError("conflict", "This viva is not waiting in the queue.")

    accommodation = _accommodation_for(session, user.id, assignment.id)
    viva_grace = grace_deadline_for_viva(session, viva, assignment, accommodation)
    if current_time >= viva_grace:
        raise AppError("viva_window_closed", "This viva's grace period has ended.")

    cap = assignment_cap(assignment)
    active_slots = count_active_slots(session, assignment.id, current_time)
    if viva_queue.available_slots(cap, active_slots) > 0:
        viva, assignment, _ = _own_viva_with_assignment_lock(session, user, viva_id)
        _require_tab_token(session, viva, tab_token, now=current_time)
        if viva.state == "waiting":
            reconcile_queue(session, assignment, now=current_time)
            session.commit()
        else:
            session.rollback()
        if viva.state == "question_shown":
            return VivaQueueOut(position=0, estimated_wait_seconds=0)
        if viva.state == "expired":
            raise AppError("viva_window_closed", "This viva's grace period has ended.")
        if viva.state != "waiting":
            raise AppError("conflict", "This viva is not waiting in the queue.")
        cap = assignment_cap(assignment)

    position = viva.queue_position or 1
    return VivaQueueOut(
        position=position,
        estimated_wait_seconds=viva_queue.estimate_wait_seconds(
            position,
            cap=cap,
            timings=Timings.from_settings(assignment.settings),
        ),
    )


def record_events(
    session: Session,
    user: User,
    viva_id: uuid.UUID,
    payload: VivaEventsRequest,
    *,
    tab_token: str | None = None,
    now: datetime | None = None,
) -> None:
    """POST /vivas/{id}/events: persist a batch of browser integrity events (M14).

    Browser `reload` events are accepted for client compatibility and ignored:
    POST /vivas/{id}/attach is the single authoritative reload counter and writer
    of server `reload` IntegrityEvents (guide §6.3).
    """
    current_time = now or datetime.now(UTC)
    viva, _, _ = _own_viva(session, user, viva_id)
    _require_tab_token(session, viva, tab_token, now=current_time)
    if viva.started_at is None or not state_machine.is_open(viva):
        raise AppError("conflict", "Events can only be recorded while the viva is running.")

    turn_ids = {event.turn_id for event in payload.events if event.turn_id is not None}
    if turn_ids:
        found_ids = set(
            session.scalars(
                select(Turn.id).where(Turn.session_id == viva.id, Turn.id.in_(turn_ids))
            ).all()
        )
        if found_ids != turn_ids:
            raise AppError(
                "validation_error",
                "Invalid request.",
                fields={"events": "One or more turn IDs do not belong to this viva."},
            )

    for event in payload.events:
        if event.type == "reload":
            continue
        session.add(
            IntegrityEvent(
                session_id=viva.id,
                turn_id=event.turn_id,
                type=event.type,
                source="browser",
                at=event.at.astimezone(UTC),
                detail=event.detail,
            )
        )

    session.commit()


def finish_viva(
    session: Session,
    mailer: Mailer,
    user: User,
    viva_id: uuid.UUID,
    *,
    tab_token: str | None = None,
    now: datetime | None = None,
) -> None:
    """POST /vivas/{id}/finish: submit the viva, promote the queue, queue scoring,
    and notify lecturers."""
    current_time = now or datetime.now(UTC)
    viva, assignment, course = _own_viva_with_assignment_lock(session, user, viva_id)
    _require_tab_token(session, viva, tab_token, now=current_time)
    if viva.started_at is None:
        raise AppError("conflict", "This viva has not started yet.")
    if viva.state != "deciding":
        raise AppError("conflict", "Finish all questions before submitting the viva.")

    accommodation = _accommodation_for(session, user.id, assignment.id)
    viva_grace = grace_deadline_for_viva(session, viva, assignment, accommodation)
    if current_time >= viva_grace:
        session.rollback()
        raise AppError("viva_window_closed", "This viva's grace period has ended.")

    _, approved_questions = _approved_questions(session, assignment, user.id, accommodation)
    turns = list(session.scalars(select(Turn).where(Turn.session_id == viva.id)).all())
    asked_ids = {t.question_id for t in turns if t.kind == "question" and t.question_id is not None}
    prompt_ids = {t.id for t in turns if t.kind in ("question", "follow_up")}
    answered_ids = {
        t.reply_to_turn_id for t in turns if t.kind == "answer" and t.reply_to_turn_id is not None
    }
    if any(q.id not in asked_ids for q in approved_questions) or not prompt_ids.issubset(
        answered_ids
    ):
        raise AppError("conflict", "Finish all questions before submitting the viva.")

    state_machine.transition(viva, "scoring")
    viva.finished_at = current_time
    viva.interrupted_at = None
    enqueue_job(session, job_type="score", target_id=viva.id, course_id=course.id)
    reconcile_queue(session, assignment, now=current_time)
    session.commit()

    # Sent after commit so row locks are never held across network I/O.
    for lecturer in _course_lecturers(session, course):
        prefs = lecturer.notification_prefs or {}
        if not prefs.get("viva_submitted", True):
            continue
        mailer.send(
            session,
            to=lecturer.email,
            email=templates.viva_submitted(
                frontend_url=mailer.frontend_url,
                recipient_name=lecturer.display_name,
                student_name=user.display_name,
                assignment_title=assignment.title,
                viva_id=str(viva.id),
                course_name=course.name,
            ),
            related_id=viva.id,
            course_id=course.id,
        )
    session.commit()
    logger.info("Viva finished viva_id=%s", viva.id)


def submit_survey(
    session: Session,
    user: User,
    viva_id: uuid.UUID,
    payload: SurveyRequest,
    *,
    now: datetime | None = None,
) -> None:
    """POST /vivas/{id}/survey: save the optional fairness survey once after finishing (ST5)."""
    current_time = now or datetime.now(UTC)
    viva, _, _ = _own_viva(session, user, viva_id)
    if viva.state not in _SUBMITTED_STATES:
        raise AppError("conflict", "You can submit the survey after finishing the viva.")
    already_sent = bool(
        session.scalar(select(exists().where(SurveyResponse.session_id == viva.id)))
    )
    if already_sent:
        raise AppError("conflict", "You have already submitted the survey for this viva.")

    cleaned_comment = payload.comment.strip() if payload.comment is not None else None
    session.add(
        SurveyResponse(
            session_id=viva.id,
            answers=payload.answers.model_dump(exclude_none=True),
            comment=cleaned_comment or None,
            submitted_at=current_time,
        )
    )
    session.commit()


class FollowUpDecider(Protocol):
    """Pluggable hook for PBI-22 follow-up decisions (docs/fix-later.md)."""

    def __call__(
        self,
        *,
        session: Session,
        viva: VivaSession,
        assignment: Assignment,
        question: Question,
        answer_turn: Turn,
        follow_ups_on_question: int,
    ) -> str | None: ...


def _viva_author_names(
    session: Session, assignment_id: uuid.UUID, student_id: uuid.UUID
) -> list[str]:
    """Collect display names, Git author names, and emails for the student's team (PBI-86)."""
    team_ids = list(
        session.scalars(
            select(TeamMember.team_id).where(
                TeamMember.assignment_id == assignment_id,
                TeamMember.user_id == student_id,
            )
        ).all()
    )
    names: list[str] = []
    student_row = session.execute(
        select(User.display_name, User.email).where(User.id == student_id)
    ).first()
    if student_row is not None:
        names.extend(value for value in student_row if value)
    if team_ids:
        git_rows = session.execute(
            select(GitAlias.git_name, GitAlias.git_email).where(GitAlias.team_id.in_(team_ids))
        ).all()
        member_rows = session.execute(
            select(User.display_name, User.email)
            .join(TeamMember, TeamMember.user_id == User.id)
            .where(TeamMember.team_id.in_(team_ids))
        ).all()
        names.extend(value for pair in (*git_rows, *member_rows) for value in pair if value)
    return names


def make_follow_up_decider(settings: Settings) -> FollowUpDecider:
    """Build the PBI-22 follow-up decider wired into GET /vivas/{id}/next."""

    def _decide(
        *,
        session: Session,
        viva: VivaSession,
        assignment: Assignment,
        question: Question,
        answer_turn: Turn,
        follow_ups_on_question: int,
    ) -> str | None:
        prior_answers = session.scalars(
            select(Turn)
            .where(
                Turn.session_id == viva.id,
                Turn.question_id == question.id,
                Turn.kind == "answer",
            )
            .order_by(Turn.seq.asc())
        ).all()
        transcript = " ".join(turn.text.strip() for turn in prior_answers if turn.text)
        timings = Timings.from_settings(assignment.settings)
        author_names = _viva_author_names(session, assignment.id, viva.user_id)

        decision = decide_follow_up(
            get_router(session, settings),
            load_prompt("follow_up_decision"),
            FollowUpContext(
                question_text=question.text,
                snippet=question.snippet,
                expected_points=list(question.expected_points),
                transcript=transcript,
            ),
            follow_ups_used_in_session=viva.follow_ups_used,
            follow_ups_used_on_question=follow_ups_on_question,
            max_follow_ups_per_question=timings.follow_ups_per_question,
            max_follow_ups_per_session=timings.follow_ups_per_viva,
            course_id=assignment.course_id,
            author_names=author_names,
        )
        if decision.injection_attempt:
            session.add(
                Flag(
                    session_id=viva.id,
                    turn_id=answer_turn.id,
                    type="injection",
                    reason="The AI reported an instruction embedded in the spoken answer.",
                    severity="review",
                )
            )
        if decision.action == "follow_up" and decision.follow_up_text.strip():
            return decision.follow_up_text.strip()
        return None

    return _decide


_ACTIVE_TURN_STATES: frozenset[str] = frozenset(
    {"question_shown", "thinking", "recording", "transcribing", "deciding", "interrupted"}
)


def _turn_next_out(
    viva: VivaSession,
    prompt_turn: Turn,
    question: Question,
    *,
    index: int,
    total: int,
    timings: Timings,
    extra_pct: int,
    now: datetime,
) -> VivaNextOut:
    shown_at = prompt_turn.shown_at or now
    text = prompt_turn.text or question.text
    computed = deadlines.compute_turn_timing(
        text,
        timings,
        shown_at=shown_at,
        now=now,
        extra_time_pct=extra_pct,
    )
    stored_deadline = prompt_turn.answer_deadline or computed.answer_deadline
    return VivaNextOut(
        session_id=viva.id,
        state=viva.state,
        turn=NextTurnOut(
            id=prompt_turn.id,
            kind=prompt_turn.kind,  # type: ignore[arg-type]
            index=index,
            total=total,
            text=text,
            code=TurnCodeOut(
                file_path=question.file_path,
                start_line=question.start_line,
                end_line=question.end_line,
                snippet=question.snippet,
            ),
        ),
        timing=TurnTimingOut(
            thinking_seconds=computed.thinking_seconds,
            answer_seconds=computed.answer_seconds,
            read_aloud_seconds=read_aloud_seconds(word_count(text)),
            shown_at=shown_at,
            answer_deadline=stored_deadline,
            seconds_left=deadlines.remaining_seconds(now, stored_deadline),
        ),
        replays_left=deadlines.DEFAULT_REPLAYS,
        queue=None,
        paused_reason=None,
    )


def _approved_questions(
    session: Session,
    assignment: Assignment,
    user_id: uuid.UUID,
    accommodation: Accommodation | None,
) -> tuple[list[Question], list[Question]]:
    """Load the student's questions, enforcing the M8 approval gate (is_approved)."""
    all_questions = list(
        session.scalars(
            select(Question)
            .where(Question.assignment_id == assignment.id, Question.user_id == user_id)
            .order_by(Question.created_at.asc(), Question.id.asc())
        ).all()
    )
    mix = AssignmentSettings.model_validate(assignment.settings).question_mix.model_dump()
    short_viva_questions = accommodation.short_viva_questions if accommodation is not None else None
    if not is_approved(all_questions, mix, short_viva_questions):
        raise AppError("conflict", "Questions for this viva have not been approved yet.")
    approved = [q for q in all_questions if q.status == "selected" and q.approved_at is not None]
    return all_questions, approved


def _non_active_next_out(viva: VivaSession) -> VivaNextOut | None:
    if viva.state == "waiting":
        return VivaNextOut(
            session_id=viva.id,
            state="waiting",
            turn=None,
            timing=None,
            replays_left=0,
            queue=VivaQueueOut(position=viva.queue_position or 1, estimated_wait_seconds=0),
            paused_reason=None,
        )
    if viva.state == "paused":
        return VivaNextOut(
            session_id=viva.id,
            state="paused",
            turn=None,
            timing=None,
            replays_left=0,
            queue=None,
            paused_reason=viva.paused_reason,
        )
    if viva.state in _SUBMITTED_STATES:
        return VivaNextOut(
            session_id=viva.id,
            state=viva.state,
            turn=None,
            timing=None,
            replays_left=0,
            queue=None,
            paused_reason=None,
        )
    return None


def _load_viva_turns(session: Session, viva_id: uuid.UUID) -> list[Turn]:
    return list(
        session.scalars(
            select(Turn)
            .where(Turn.session_id == viva_id)
            .order_by(Turn.seq.asc())
            .execution_options(populate_existing=True)
        ).all()
    )


def _unanswered_prompt(turns: list[Turn]) -> Turn | None:
    answered_ids = {
        t.reply_to_turn_id for t in turns if t.kind == "answer" and t.reply_to_turn_id is not None
    }
    return next(
        (
            t
            for t in reversed(turns)
            if t.kind in ("question", "follow_up") and t.id not in answered_ids
        ),
        None,
    )


def get_next_turn(
    session: Session,
    user: User,
    viva_id: uuid.UUID,
    *,
    tab_token: str | None = None,
    now: datetime | None = None,
    follow_up_decider: FollowUpDecider | None = None,
) -> VivaNextOut:
    """GET /vivas/{id}/next: return the current unanswered turn, close an expired
    one as `no_answer`, or serve the next approved question / follow-up (guide §6.3).

    Never holds a row lock on `Assignment` or `VivaSession` while calling the
    follow-up AI:
    - While `waiting`, reads unlocked and takes `Assignment -> VivaSession` ONLY
      when a concurrency slot is open to promote out of the queue (committing the
      promotion immediately so the `Assignment` lock is released before serving).
    - For active vivas, reads unlocked, runs the AI decision with zero locks held,
      then locks ONLY `VivaSession` (`FOR UPDATE`) to persist. That cannot deadlock
      with `reconcile_queue()` because promotion only locks `waiting` rows.
    """
    current_time = now or datetime.now(UTC)
    viva, assignment, _ = _own_viva_unlocked(session, user, viva_id)
    _require_tab_token(session, viva, tab_token, now=current_time)

    if viva.state == "waiting":
        accommodation = _accommodation_for(session, user.id, assignment.id)
        viva_grace = grace_deadline_for_viva(session, viva, assignment, accommodation)
        if current_time >= viva_grace:
            raise AppError("viva_window_closed", "This viva's grace period has ended.")
        cap = assignment_cap(assignment)
        active_slots = count_active_slots(session, assignment.id, current_time)
        if viva_queue.available_slots(cap, active_slots) == 0:
            position = viva.queue_position or 1
            return VivaNextOut(
                session_id=viva.id,
                state="waiting",
                turn=None,
                timing=None,
                replays_left=0,
                queue=VivaQueueOut(
                    position=position,
                    estimated_wait_seconds=viva_queue.estimate_wait_seconds(
                        position,
                        cap=cap,
                        timings=Timings.from_settings(assignment.settings),
                    ),
                ),
                paused_reason=None,
            )

        # A slot looks open: take Assignment -> VivaSession lock only for promotion.
        viva, assignment, _ = _own_viva_with_assignment_lock(session, user, viva_id)
        _require_tab_token(session, viva, tab_token, now=current_time, log_second_tab=False)
        if viva.state == "waiting":
            accommodation = _accommodation_for(session, user.id, assignment.id)
            viva_grace = grace_deadline_for_viva(session, viva, assignment, accommodation)
            if current_time >= viva_grace:
                session.rollback()
                raise AppError("viva_window_closed", "This viva's grace period has ended.")
            reconcile_queue(session, assignment, now=current_time)
            if viva.state == "waiting":
                cap = assignment_cap(assignment)
                position = viva.queue_position or 1
                session.commit()
                return VivaNextOut(
                    session_id=viva.id,
                    state="waiting",
                    turn=None,
                    timing=None,
                    replays_left=0,
                    queue=VivaQueueOut(
                        position=position,
                        estimated_wait_seconds=viva_queue.estimate_wait_seconds(
                            position,
                            cap=cap,
                            timings=Timings.from_settings(assignment.settings),
                        ),
                    ),
                    paused_reason=None,
                )
            if viva.state == "expired":
                session.commit()
                raise AppError("viva_window_closed", "This viva's grace period has ended.")
            # Commit promotion now so the Assignment lock is released immediately.
            session.commit()
        else:
            # No longer waiting (already promoted concurrently); release Assignment lock.
            session.rollback()

    early = _non_active_next_out(viva)
    if early is not None:
        return early
    if viva.state not in _ACTIVE_TURN_STATES:
        raise AppError("conflict", "This viva is not currently running.")

    accommodation = _accommodation_for(session, user.id, assignment.id)
    viva_grace = grace_deadline_for_viva(session, viva, assignment, accommodation)
    if current_time >= viva_grace:
        session.rollback()
        raise AppError("viva_window_closed", "This viva's grace period has ended.")

    timings = Timings.from_settings(assignment.settings)
    extra_pct = accommodation.extra_time_pct if accommodation is not None else 0

    all_questions, approved_questions = _approved_questions(
        session, assignment, user.id, accommodation
    )
    questions_by_id = {q.id: q for q in all_questions}
    total = len(approved_questions)
    index_by_id = {q.id: idx for idx, q in enumerate(approved_questions, start=1)}

    turns = _load_viva_turns(session, viva.id)
    unanswered = _unanswered_prompt(turns)
    if unanswered is not None and viva.state != "interrupted":
        deadline = unanswered.answer_deadline
        if deadline is None or not deadlines.is_turn_expired(current_time, deadline):
            q = questions_by_id.get(unanswered.question_id) if unanswered.question_id else None
            if q is None:
                raise AppError("conflict", "Question for the current turn is missing.")
            idx = index_by_id.get(q.id, max(1, viva.current_question))
            return _turn_next_out(
                viva,
                unanswered,
                q,
                index=idx,
                total=total,
                timings=timings,
                extra_pct=extra_pct,
                now=current_time,
            )

    # Run the pluggable follow-up AI decision with NO row lock held on VivaSession.
    decided_answer_id: uuid.UUID | None = None
    decided_question_id: uuid.UUID | None = None
    follow_up_text: str | None = None
    pending_flags: list[tuple[uuid.UUID, uuid.UUID | None, str, str, str]] = []
    if (
        unanswered is None
        and viva.state in ("deciding", "interrupted")
        and follow_up_decider is not None
    ):
        last_answer = next((t for t in reversed(turns) if t.kind == "answer"), None)
        last_q = (
            questions_by_id.get(last_answer.question_id)
            if last_answer is not None and last_answer.question_id is not None
            else None
        )
        if (
            last_answer is not None
            and last_q is not None
            and not last_answer.no_answer
            and not last_answer.silent
            and not last_answer.needs_audio_review
            and viva.follow_ups_used < timings.follow_ups_per_viva
        ):
            follow_ups_on_q = sum(
                1 for t in turns if t.kind == "follow_up" and t.question_id == last_q.id
            )
            if follow_ups_on_q < timings.follow_ups_per_question:
                try:
                    follow_up_text = follow_up_decider(
                        session=session,
                        viva=viva,
                        assignment=assignment,
                        question=last_q,
                        answer_turn=last_answer,
                        follow_ups_on_question=follow_ups_on_q,
                    )
                except ProviderError as exc:
                    session.rollback()
                    raise AppError("ai_unavailable", _AI_PAUSE_MESSAGE) from exc
                except AppError as exc:
                    if exc.code == "ai_unavailable":
                        session.rollback()
                        raise AppError("ai_unavailable", _AI_PAUSE_MESSAGE) from exc
                    raise
                decided_answer_id = last_answer.id
                decided_question_id = last_q.id
                # Detach any Flag rows added by the decider so a losing
                # concurrent /next call doesn't write duplicate flags.
                for obj in list(session.new):
                    if isinstance(obj, Flag):
                        pending_flags.append(
                            (obj.session_id, obj.turn_id, obj.type, obj.reason, obj.severity)
                        )
                        session.expunge(obj)

    # Lock VivaSession only now, re-read state and turns, and apply the transition.
    viva, assignment, _ = _own_viva(session, user, viva_id, populate_existing=True)
    # The AI decision takes seconds, and the student sees the turn only after it: a new
    # turn's time starts now, not when the request came in.
    current_time = now or datetime.now(UTC)
    # The token was valid when this request started, so a new one now usually means the
    # page was refreshed during the AI call. A real second tab is logged on the older
    # tab's next request.
    _require_tab_token(session, viva, tab_token, now=current_time, log_second_tab=False)
    locked_early = _non_active_next_out(viva)
    if locked_early is not None:
        session.rollback()
        return locked_early
    if viva.state not in _ACTIVE_TURN_STATES:
        session.rollback()
        raise AppError("conflict", "This viva is not currently running.")

    turns = _load_viva_turns(session, viva.id)
    next_seq = (turns[-1].seq + 1) if turns else 1
    unanswered = _unanswered_prompt(turns)

    mutated = False
    if unanswered is not None:
        deadline = unanswered.answer_deadline
        if deadline is not None and deadlines.is_turn_expired(current_time, deadline):
            no_ans = close_turn_as_no_answer(
                session,
                viva,
                unanswered,
                seq=next_seq,
                now=current_time,
            )
            turns.append(no_ans)
            next_seq += 1
            if viva.state != "deciding":
                state_machine.transition(viva, "deciding")
            viva.interrupted_at = None
            mutated = True
            decided_answer_id = None
        else:
            q = questions_by_id.get(unanswered.question_id) if unanswered.question_id else None
            if q is None:
                session.rollback()
                raise AppError("conflict", "Question for the current turn is missing.")
            idx = index_by_id.get(q.id, max(1, viva.current_question))
            if viva.state == "interrupted":
                state_machine.transition(viva, "question_shown")
                viva.interrupted_at = None
                mutated = True
            if mutated:
                session.commit()
            else:
                session.rollback()
            return _turn_next_out(
                viva,
                unanswered,
                q,
                index=idx,
                total=total,
                timings=timings,
                extra_pct=extra_pct,
                now=current_time,
            )
    elif viva.state == "interrupted" and turns:
        # Reload happened after the latest prompt's answer was already saved (§10):
        # return to `deciding`, never back to the answered question.
        state_machine.transition(viva, "deciding")
        viva.interrupted_at = None
        mutated = True

    if decided_answer_id is not None and viva.state == "deciding":
        latest_answer = next((t for t in reversed(turns) if t.kind == "answer"), None)
        last_q = (
            questions_by_id.get(decided_question_id) if decided_question_id is not None else None
        )
        if (
            latest_answer is not None
            and latest_answer.id == decided_answer_id
            and last_q is not None
        ):
            for (
                flag_session_id,
                flag_turn_id,
                flag_type,
                flag_reason,
                flag_severity,
            ) in pending_flags:
                already_flagged = session.scalar(
                    select(
                        exists().where(
                            Flag.session_id == flag_session_id,
                            Flag.turn_id == flag_turn_id,
                            Flag.type == flag_type,
                        )
                    )
                )
                if not already_flagged:
                    session.add(
                        Flag(
                            session_id=flag_session_id,
                            turn_id=flag_turn_id,
                            type=flag_type,
                            reason=flag_reason,
                            severity=flag_severity,
                        )
                    )
                    mutated = True

            rechecked_follow_ups_on_q = sum(
                1 for t in turns if t.kind == "follow_up" and t.question_id == last_q.id
            )
            if (
                follow_up_text
                and viva.follow_ups_used < timings.follow_ups_per_viva
                and rechecked_follow_ups_on_q < timings.follow_ups_per_question
            ):
                timing = deadlines.compute_turn_timing(
                    follow_up_text,
                    timings,
                    shown_at=current_time,
                    now=current_time,
                    extra_time_pct=extra_pct,
                )
                prompt_turn = Turn(
                    session_id=viva.id,
                    question_id=last_q.id,
                    seq=next_seq,
                    kind="follow_up",
                    text=follow_up_text,
                    shown_at=current_time,
                    answer_deadline=timing.answer_deadline,
                )
                session.add(prompt_turn)
                viva.follow_ups_used += 1
                state_machine.transition(viva, "question_shown")
                session.commit()
                return _turn_next_out(
                    viva,
                    prompt_turn,
                    last_q,
                    index=index_by_id.get(last_q.id, max(1, viva.current_question)),
                    total=total,
                    timings=timings,
                    extra_pct=extra_pct,
                    now=current_time,
                )

    asked_ids = {t.question_id for t in turns if t.kind == "question" and t.question_id is not None}
    next_question = next((q for q in approved_questions if q.id not in asked_ids), None)
    if next_question is None:
        if mutated:
            session.commit()
        else:
            session.rollback()
        return VivaNextOut(
            session_id=viva.id,
            state=viva.state,
            turn=None,
            timing=None,
            replays_left=0,
            queue=None,
            paused_reason=None,
        )

    timing = deadlines.compute_turn_timing(
        next_question.text,
        timings,
        shown_at=current_time,
        now=current_time,
        extra_time_pct=extra_pct,
    )
    prompt_turn = Turn(
        session_id=viva.id,
        question_id=next_question.id,
        seq=next_seq,
        kind="question",
        text=next_question.text,
        shown_at=current_time,
        answer_deadline=timing.answer_deadline,
    )
    session.add(prompt_turn)
    viva.current_question = len(asked_ids) + 1
    if next_question.first_shown_at is None:
        next_question.first_shown_at = current_time
    if viva.state != "question_shown":
        state_machine.transition(viva, "question_shown")
    viva.interrupted_at = None
    session.commit()
    return _turn_next_out(
        viva,
        prompt_turn,
        next_question,
        index=index_by_id[next_question.id],
        total=total,
        timings=timings,
        extra_pct=extra_pct,
        now=current_time,
    )


def parse_pauses_ms(raw: str | None) -> list[int] | None:
    """Parse optional JSON integer list for `pauses_ms` in multipart /answers form."""
    if raw is None or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise AppError(
            "validation_error",
            "Invalid request.",
            fields={"pauses_ms": "Must be a JSON array of non-negative integers."},
        ) from exc
    if not isinstance(parsed, list) or any(
        isinstance(item, bool) or not isinstance(item, int) or item < 0 for item in parsed
    ):
        raise AppError(
            "validation_error",
            "Invalid request.",
            fields={"pauses_ms": "Must be a JSON array of non-negative integers."},
        )
    return parsed


def _validate_answer_fields(
    *,
    speech_start_ms: int | None,
    clicked_line: int | None,
    click_ms: int | None,
    recorded_at: datetime | None = None,
) -> None:
    fields: dict[str, str] = {}
    if speech_start_ms is not None and speech_start_ms < 0:
        fields["speech_start_ms"] = "Must be 0 or greater."
    if clicked_line is not None and clicked_line < 1:
        fields["clicked_line"] = "Must be 1 or greater."
    if click_ms is not None and click_ms < 0:
        fields["click_ms"] = "Must be 0 or greater."
    if recorded_at is not None and recorded_at.tzinfo is None:
        fields["recorded_at"] = "Must include a timezone."
    if fields:
        raise AppError("validation_error", "Invalid request.", fields=fields)


def submit_answer(
    session: Session,
    settings: Settings,
    audio_storage: AudioStorage,
    user: User,
    viva_id: uuid.UUID,
    *,
    turn_id: uuid.UUID,
    audio_upload: object,
    speech_start_ms: int | None = None,
    pauses_ms: list[int] | None = None,
    clicked_line: int | None = None,
    click_ms: int | None = None,
    saved_before_reload: bool = False,
    recorded_at: datetime | None = None,
    tab_token: str | None = None,
    now: datetime | None = None,
) -> VivaAnswerOut:
    """POST /vivas/{id}/answers: save & transcribe one turn's audio (idempotent on `turn_id`)."""
    current_time = now or datetime.now(UTC)
    viva, assignment, course = _own_viva(session, user, viva_id)
    _require_tab_token(session, viva, tab_token, now=current_time)

    prompt_turn = session.scalar(
        select(Turn).where(
            Turn.id == turn_id,
            Turn.session_id == viva.id,
            Turn.kind.in_(("question", "follow_up")),
        )
    )
    if prompt_turn is None:
        raise _not_found()

    existing = session.scalar(
        select(Turn)
        .where(
            Turn.session_id == viva.id,
            Turn.reply_to_turn_id == prompt_turn.id,
            Turn.kind == "answer",
        )
        .with_for_update()
    )
    if existing is not None and not existing.no_answer:
        session.rollback()
        return VivaAnswerOut(turn_id=prompt_turn.id, transcript=existing.text or "")

    # Never mutate answers after finish/pause/submission/expiry (e.g., while scoring runs).
    if viva.state not in _ACTIVE_TURN_STATES:
        raise AppError("conflict", "This viva is not waiting for an answer.")

    _validate_answer_fields(
        speech_start_ms=speech_start_ms,
        clicked_line=clicked_line,
        click_ms=click_ms,
        recorded_at=recorded_at,
    )
    recorded_at_utc = recorded_at.astimezone(UTC) if recorded_at is not None else None
    audio_bytes, content_type, filename = read_audio_upload(audio_upload)  # type: ignore[arg-type]

    if existing is not None and existing.no_answer and not saved_before_reload:
        raise AppError("conflict", "The deadline for this answer has passed.")

    replacing_no_answer = bool(existing is not None and existing.no_answer and saved_before_reload)
    if not replacing_no_answer:
        if not state_machine.can_transition(viva.state, "transcribing"):
            raise AppError("conflict", "This viva is not waiting for an answer.")
        latest_prompt_seq = session.scalar(
            select(func.max(Turn.seq)).where(
                Turn.session_id == viva.id,
                Turn.kind.in_(("question", "follow_up")),
            )
        )
        if latest_prompt_seq is not None and prompt_turn.seq != latest_prompt_seq:
            raise AppError("conflict", "This viva is not waiting for an answer.")

    accommodation = _accommodation_for(session, user.id, assignment.id)
    viva_grace_deadline = grace_deadline_for_viva(session, viva, assignment, accommodation)
    if current_time >= viva_grace_deadline:
        raise AppError("viva_window_closed", "This viva's grace period has ended.")
    if prompt_turn.answer_deadline is not None and not deadlines.is_upload_accepted(
        current_time,
        prompt_turn.answer_deadline,
        saved_before_reload=saved_before_reload,
        shown_at=prompt_turn.shown_at,
        recorded_at=recorded_at_utc,
        viva_grace_deadline=viva_grace_deadline,
    ):
        raise AppError("conflict", "The deadline for this answer has passed.")

    if not replacing_no_answer:
        state_machine.transition(viva, "transcribing")
        viva.interrupted_at = None

    # Read from the file, so L11 has it even when the transcription fails.
    audio_seconds = measure_seconds(audio_bytes)
    answer_id = existing.id if existing is not None else uuid.uuid4()
    audio_key = answer_audio_key(viva.id, answer_id, content_type)
    try:
        audio_storage.save(audio_key, audio_bytes)
    except StorageError as exc:
        raise AppError("internal_error", "Could not store answer audio.") from exc

    try:
        language = str(assignment.settings.get("language", "en"))
        try:
            transcript = get_router(session, settings).transcribe(
                audio_bytes,
                language,
                filename=filename,
                content_type=content_type,
                course_id=course.id,
                audio_seconds=audio_seconds,
            )
            transcribed_text: str | None = transcript.text
            segments = transcript.segments
            transcription_failed = False
        except AppError:
            # PBI-21 / design section 10: LLMRouter.transcribe already retried once.
            # Keep the audio, flag needs_audio_review, and let the viva continue.
            transcribed_text, segments, transcription_failed = None, (), True

        # ST4 always sends pauses_ms and omits speech_start_ms when the browser
        # mic heard no speech (engineering guide §6.3).
        client_reported_silence = speech_start_ms is None and pauses_ms is not None
        outcome = build_outcome(
            transcribed_text=transcribed_text,
            segments=segments,
            client_reported_silence=client_reported_silence,
            transcription_failed=transcription_failed,
        )

        longest_pause = max(pauses_ms) if pauses_ms else None
        if existing is not None:
            existing.text = outcome.text
            existing.audio_key = audio_key
            existing.audio_seconds = audio_seconds
            existing.started_at = recorded_at_utc
            existing.speech_start_ms = speech_start_ms
            existing.pauses_ms = pauses_ms
            existing.longest_pause_ms = longest_pause
            existing.clicked_line = clicked_line
            existing.click_ms = click_ms
            existing.no_answer = False
            existing.silent = outcome.silent
            existing.needs_audio_review = outcome.needs_audio_review
        else:
            max_seq = session.scalar(
                select(func.coalesce(func.max(Turn.seq), 0)).where(Turn.session_id == viva.id)
            )
            session.add(
                Turn(
                    id=answer_id,
                    session_id=viva.id,
                    question_id=prompt_turn.question_id,
                    reply_to_turn_id=prompt_turn.id,
                    seq=int(max_seq or 0) + 1,
                    kind="answer",
                    text=outcome.text,
                    audio_key=audio_key,
                    audio_seconds=audio_seconds,
                    started_at=recorded_at_utc,
                    speech_start_ms=speech_start_ms,
                    pauses_ms=pauses_ms,
                    longest_pause_ms=longest_pause,
                    clicked_line=clicked_line,
                    click_ms=click_ms,
                    no_answer=False,
                    silent=outcome.silent,
                    needs_audio_review=outcome.needs_audio_review,
                )
            )
        session.flush()

        if outcome.needs_audio_review:
            session.add(
                Flag(
                    session_id=viva.id,
                    turn_id=answer_id,
                    type="needs_audio_review",
                    reason="Transcription failed twice; listen to the saved audio.",
                    severity="review",
                )
            )
        elif outcome.silent:
            session.add(
                Flag(
                    session_id=viva.id,
                    turn_id=answer_id,
                    type="silent_audio",
                    reason="No speech was detected in this answer.",
                    severity="info",
                )
            )

        if not replacing_no_answer and viva.state == "transcribing":
            state_machine.transition(viva, "deciding")
        session.commit()
    except Exception:
        session.rollback()
        try:
            audio_storage.delete([audio_key])
        except Exception:
            logger.warning("Failed to clean up orphaned answer audio viva_id=%s", viva.id)
        raise
    return VivaAnswerOut(turn_id=prompt_turn.id, transcript=outcome.text or "")


def _out(viva: VivaSession) -> VivaConsentOut:
    return VivaConsentOut(
        id=viva.id,
        state=viva.state,
        consent=VivaConsent(version=viva.consent_version, given_at=viva.consent_at),
    )


def give_consent(
    session: Session,
    user: User,
    viva_id: uuid.UUID,
    payload: ConsentRequest,
    *,
    now: datetime | None = None,
) -> VivaConsentOut:
    """Record consent to the text version shown and move the viva to the mic check
    (M9). Repeating it once given changes nothing and answers the same."""
    current_time = now or datetime.now(UTC)
    viva, assignment, course = _own_viva(session, user, viva_id)
    if state_machine.consent_given(viva):
        result = _out(viva)
        session.rollback()  # nothing changed; release the row lock
        return result
    accommodation = _accommodation_for(session, user.id, assignment.id)
    _check_window(viva, assignment, current_time, accommodation)
    if payload.consent_version != CONSENT_VERSION:
        raise AppError(
            "conflict",
            "The consent text has changed. Reload the page and read it again.",
        )
    previous = viva.state
    state_machine.give_consent(viva, version=CONSENT_VERSION, now=current_time)
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="VivaSession",
        entity_id=viva.id,
        action="consent",
        before={"state": previous},
        after={"state": viva.state, "consent_version": CONSENT_VERSION},
    )
    session.commit()
    return _out(viva)


def transcribe_mic_check(
    session: Session,
    settings: Settings,
    user: User,
    viva_id: uuid.UUID,
    audio: bytes,
    *,
    filename: str,
    content_type: str,
    now: datetime | None = None,
) -> MicCheckOut:
    """Transcribe a short test clip; persist only the transcript and attempt count."""
    current_time = now or datetime.now(UTC)
    viva, assignment, _ = _own_viva(session, user, viva_id)
    if viva.state != state_machine.MIC_CHECK or viva.consent_at is None:
        raise AppError("conflict", "Consent is required before the microphone check.")
    if viva.mic_check_confirmed_at is not None:
        raise AppError("conflict", "The microphone check is already confirmed.")
    accommodation = _accommodation_for(session, user.id, assignment.id)
    _check_window(viva, assignment, current_time, accommodation)
    if viva.mic_check_tries >= MIC_CHECK_MAX_TRIES:
        raise AppError("conflict", "No microphone check attempts remain.")

    transcript = get_router(session, settings).transcribe(
        audio,
        "en",
        filename=filename,
        content_type=content_type,
        course_id=assignment.course_id,
        audio_seconds=measure_seconds(audio),
    )
    viva.mic_check_tries += 1
    viva.mic_check_transcript = transcript.text
    session.commit()
    return MicCheckOut(
        id=viva.id,
        transcript=transcript.text,
        segments=[TranscriptSegmentOut(**segment) for segment in transcript.segments],
        tries_left=MIC_CHECK_MAX_TRIES - viva.mic_check_tries,
    )


def confirm_mic_check(
    session: Session,
    user: User,
    viva_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> MicCheckConfirmOut:
    """Record that the student accepts the latest mic-check transcript."""
    current_time = now or datetime.now(UTC)
    viva, assignment, _ = _own_viva(session, user, viva_id)
    if viva.state != state_machine.MIC_CHECK or viva.consent_at is None:
        raise AppError("conflict", "Consent is required before confirming the microphone check.")
    accommodation = _accommodation_for(session, user.id, assignment.id)
    _check_window(viva, assignment, current_time, accommodation)
    if viva.mic_check_confirmed_at is None:
        if viva.mic_check_tries == 0 or viva.mic_check_transcript is None:
            raise AppError("conflict", "Transcribe a microphone check before confirming it.")
        viva.mic_check_confirmed_at = current_time
        session.commit()
    else:
        session.rollback()
    return MicCheckConfirmOut(id=viva.id, confirmed_at=viva.mic_check_confirmed_at)


def _course_lecturers(session: Session, course: Course) -> list[User]:
    """The owner and co-owners: everyone who can arrange an in-person viva."""
    return list(
        session.scalars(
            select(User)
            .join(CourseMember, CourseMember.user_id == User.id)
            .where(CourseMember.course_id == course.id, CourseMember.role == "lecturer")
            .order_by(User.email)
        ).all()
    )


def decline_consent(
    session: Session,
    mailer: Mailer,
    user: User,
    viva_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> VivaConsentOut:
    """The student does not consent (ST2): the viva becomes declined and every
    lecturer of the course is emailed once. Repeating it changes nothing and
    sends no second email. The student can still consent while the window is open."""
    current_time = now or datetime.now(UTC)
    viva, assignment, course = _own_viva(session, user, viva_id)
    if state_machine.consent_declined(viva):
        result = _out(viva)
        session.rollback()  # nothing changed; release the row lock
        return result
    accommodation = _accommodation_for(session, user.id, assignment.id)
    _check_window(viva, assignment, current_time, accommodation)
    previous = viva.state
    state_machine.decline_consent(viva)
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="VivaSession",
        entity_id=viva.id,
        action="decline_consent",
        before={"state": previous},
        after={"state": viva.state},
    )
    result = _out(viva)
    session.commit()

    # Sent after the commit, so the row lock isn't held while the email goes out.
    # A failed send is kept as a failed EmailLog row and never fails the request.
    for lecturer in _course_lecturers(session, course):
        mailer.send(
            session,
            to=lecturer.email,
            email=templates.consent_declined(
                frontend_url=mailer.frontend_url,
                recipient_name=lecturer.display_name,
                student_name=user.display_name,
                assignment_title=assignment.title,
                assignment_id=str(assignment.id),
                course_name=course.name,
            ),
            related_id=viva.id,
            course_id=course.id,
        )
    session.commit()
    logger.info("Consent declined viva_id=%s", viva.id)
    return result
