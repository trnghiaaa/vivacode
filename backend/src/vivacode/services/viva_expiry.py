"""Scheduled expiry and grace-period auto-submission for vivas (PBI-31, design §10, §18).

Called only from tasks/tick.py inside each task's savepoint: never commits.
"""

import uuid
from datetime import datetime

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from vivacode.models import Accommodation, Assignment, Flag, Job, Turn, VivaSession
from vivacode.services.jobs import enqueue_job
from vivacode.services.vivas import (
    close_turn_as_no_answer,
    effective_closes_at,
    grace_deadline_for_viva,
)
from vivacode.viva import state_machine

# Per design §10: opened, unstarted states expire at window close; `not_open` never expires.
UNSTARTED_EXPIRABLE_STATES: tuple[str, ...] = ("ready", "consent", "mic_check", "declined")

# Per design §10: started, unfinished states submit at the end of the grace period.
STARTED_UNFINISHED_STATES: tuple[str, ...] = (
    "question_shown",
    "thinking",
    "recording",
    "transcribing",
    "deciding",
    "interrupted",
    "paused",
)

INCOMPLETE_FLAG_REASON = "The viva was not finished before the grace period ended."


def _load_context(
    session: Session,
    vivas: list[VivaSession],
) -> tuple[
    dict[uuid.UUID, Assignment],
    dict[tuple[uuid.UUID, uuid.UUID], Accommodation],
    dict[uuid.UUID, int],
]:
    """Batch-load assignments, per-student accommodations, and per-assignment max extra_time_pct."""
    assignment_ids = list({v.assignment_id for v in vivas if v.assignment_id is not None})
    if not assignment_ids:
        return {}, {}, {}

    assignments = {
        a.id: a
        for a in session.scalars(select(Assignment).where(Assignment.id.in_(assignment_ids))).all()
    }
    user_ids = list({v.user_id for v in vivas})
    accommodations = {
        (acc.user_id, acc.assignment_id): acc
        for acc in session.scalars(
            select(Accommodation).where(
                Accommodation.assignment_id.in_(assignment_ids),
                Accommodation.user_id.in_(user_ids),
            )
        ).all()
    }
    max_extra_rows = session.execute(
        select(
            Accommodation.assignment_id,
            func.coalesce(func.max(Accommodation.extra_time_pct), 0),
        )
        .where(Accommodation.assignment_id.in_(assignment_ids))
        .group_by(Accommodation.assignment_id)
    ).all()
    max_extra_by_assignment = {aid: int(pct) for aid, pct in max_extra_rows}
    return assignments, accommodations, max_extra_by_assignment


def expire_unstarted_vivas(session: Session, now: datetime) -> int:
    """Expire opened unstarted vivas after window close, and waiting vivas after grace (§10)."""
    expirable = (*UNSTARTED_EXPIRABLE_STATES, "waiting")
    candidates = list(
        session.scalars(
            select(VivaSession)
            .where(
                VivaSession.is_practice.is_(False),
                VivaSession.assignment_id.is_not(None),
                VivaSession.state.in_(expirable),
            )
            .order_by(VivaSession.id.asc())
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        ).all()
    )
    if not candidates:
        return 0

    assignments, accommodations, max_extra_by_assignment = _load_context(session, candidates)
    changed = 0
    for viva in candidates:
        if viva.state not in expirable:
            continue
        if viva.assignment_id is None:
            continue
        assignment = assignments.get(viva.assignment_id)
        if assignment is None:
            continue
        accommodation = accommodations.get((viva.user_id, assignment.id))

        if viva.state == "waiting":
            grace_deadline = grace_deadline_for_viva(
                session,
                viva,
                assignment,
                accommodation,
                max_extra_time_pct=max_extra_by_assignment.get(assignment.id, 0),
            )
            if now >= grace_deadline:
                state_machine.transition(viva, "expired")
                viva.queue_position = None
                changed += 1
        else:
            closes_at = effective_closes_at(viva, assignment, accommodation)
            if now >= closes_at:
                state_machine.transition(viva, "expired")
                changed += 1

    return changed


def submit_overdue_vivas(session: Session, now: datetime) -> int:
    """Auto-submit started unfinished vivas after the grace period with 'incomplete' flag (§10).

    Closes only an open unanswered prompt turn (does not synthesize turns for unasked
    questions), bypasses finish_viva()'s 'all answered' gate, enqueues scoring, and
    skips sending email inside the tick savepoint (see docs/fix-later.md).
    """
    candidate_ids = list(
        session.scalars(
            select(VivaSession.id)
            .where(
                VivaSession.is_practice.is_(False),
                VivaSession.assignment_id.is_not(None),
                VivaSession.state.in_(STARTED_UNFINISHED_STATES),
            )
            .order_by(VivaSession.id.asc())
        ).all()
    )
    if not candidate_ids:
        return 0

    locked_vivas: list[VivaSession] = []
    for viva_id in candidate_ids:
        locked = session.scalar(
            select(VivaSession)
            .where(VivaSession.id == viva_id)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        # Re-read state after acquiring FOR UPDATE so a viva finished concurrently is skipped.
        if locked is None or locked.state not in STARTED_UNFINISHED_STATES:
            continue
        locked_vivas.append(locked)
    if not locked_vivas:
        return 0

    assignments, accommodations, max_extra_by_assignment = _load_context(session, locked_vivas)
    changed = 0
    for viva in locked_vivas:
        if viva.assignment_id is None:
            continue
        assignment = assignments.get(viva.assignment_id)
        if assignment is None:
            continue
        accommodation = accommodations.get((viva.user_id, assignment.id))
        grace_deadline = grace_deadline_for_viva(
            session,
            viva,
            assignment,
            accommodation,
            max_extra_time_pct=max_extra_by_assignment.get(assignment.id, 0),
        )
        if now < grace_deadline:
            continue

        turns = list(
            session.scalars(
                select(Turn).where(Turn.session_id == viva.id).order_by(Turn.seq.asc())
            ).all()
        )
        answered_ids = {
            t.reply_to_turn_id
            for t in turns
            if t.kind == "answer" and t.reply_to_turn_id is not None
        }
        open_prompt = next(
            (
                t
                for t in reversed(turns)
                if t.kind in ("question", "follow_up") and t.id not in answered_ids
            ),
            None,
        )
        if open_prompt is not None:
            next_seq = (turns[-1].seq + 1) if turns else 1
            close_turn_as_no_answer(
                session,
                viva,
                open_prompt,
                seq=next_seq,
                now=now,
                reason="grace_period_ended",
            )

        has_incomplete_flag = bool(
            session.scalar(
                select(
                    exists().where(
                        Flag.session_id == viva.id,
                        Flag.type == "incomplete",
                    )
                )
            )
        )
        if not has_incomplete_flag:
            session.add(
                Flag(
                    session_id=viva.id,
                    turn_id=None,
                    type="incomplete",
                    reason=INCOMPLETE_FLAG_REASON,
                    severity="review",
                )
            )

        state_machine.transition(viva, "scoring")
        viva.finished_at = now
        viva.paused_reason = None
        viva.paused_at = None

        has_score_job = bool(
            session.scalar(
                select(
                    exists().where(
                        Job.type == "score",
                        Job.target_id == viva.id,
                        Job.status.in_(("queued", "running", "done")),
                    )
                )
            )
        )
        if not has_score_job:
            enqueue_job(
                session,
                job_type="score",
                target_id=viva.id,
                course_id=assignment.course_id,
            )
        changed += 1

    return changed
