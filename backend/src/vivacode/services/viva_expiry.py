"""Scheduled expiry and grace-period auto-submission for vivas (PBI-31, design §10, §18).

Called only from tasks/tick.py inside each task's savepoint: never commits.
"""

import uuid
from datetime import datetime

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from vivacode.models import Accommodation, Assignment, Flag, Job, Turn, VivaSession
from vivacode.services.jobs import enqueue_job
from vivacode.services.viva_queue import (
    assignment_cap,
    count_active_slots,
    reconcile_queue,
)
from vivacode.services.vivas import (
    close_turn_as_no_answer,
    effective_closes_at,
    grace_deadline_for_viva,
)
from vivacode.viva import queue as viva_queue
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


def _unlocked_candidates_past_close(
    session: Session,
    *,
    states: tuple[str, ...],
    now: datetime,
) -> list[VivaSession]:
    """Read vivas whose effective window close has passed, without taking row locks.

    Both window-close expiry and grace-period auto-submit require
    ``effective_closes_at <= now`` (since grace >= 0). Filtering without locks avoids
    holding ``FOR UPDATE`` on live vivas that are still inside their window or grace
    period while the rest of ``run_tick()`` runs.
    """
    return list(
        session.scalars(
            select(VivaSession)
            .join(Assignment, Assignment.id == VivaSession.assignment_id)
            .outerjoin(
                Accommodation,
                (Accommodation.user_id == VivaSession.user_id)
                & (Accommodation.assignment_id == VivaSession.assignment_id),
            )
            .where(
                VivaSession.is_practice.is_(False),
                VivaSession.assignment_id.is_not(None),
                VivaSession.state.in_(states),
                func.coalesce(
                    VivaSession.deadline_override,
                    Accommodation.extended_until,
                    Assignment.viva_closes_at,
                )
                <= now,
            )
            .order_by(VivaSession.id.asc())
            .execution_options(populate_existing=True)
        ).all()
    )


def _is_expirable_due(
    session: Session,
    viva: VivaSession,
    assignment: Assignment,
    accommodation: Accommodation | None,
    max_extra_time_pct: int,
    now: datetime,
) -> bool:
    if viva.state == "waiting":
        grace_deadline = grace_deadline_for_viva(
            session,
            viva,
            assignment,
            accommodation,
            max_extra_time_pct=max_extra_time_pct,
        )
        return now >= grace_deadline
    closes_at = effective_closes_at(viva, assignment, accommodation)
    return now >= closes_at


def expire_unstarted_vivas(session: Session, now: datetime) -> int:
    """Expire opened unstarted vivas after window close, and waiting vivas after grace (§10)."""
    expirable = (*UNSTARTED_EXPIRABLE_STATES, "waiting")
    candidates = _unlocked_candidates_past_close(session, states=expirable, now=now)
    if not candidates:
        return 0

    assignments, accommodations, max_extra_by_assignment = _load_context(session, candidates)
    due_ids: list[uuid.UUID] = []
    for viva in candidates:
        if viva.assignment_id is None:
            continue
        assignment = assignments.get(viva.assignment_id)
        if assignment is None:
            continue
        accommodation = accommodations.get((viva.user_id, assignment.id))
        if _is_expirable_due(
            session,
            viva,
            assignment,
            accommodation,
            max_extra_by_assignment.get(assignment.id, 0),
            now,
        ):
            due_ids.append(viva.id)
    if not due_ids:
        return 0

    locked_vivas = list(
        session.scalars(
            select(VivaSession)
            .where(VivaSession.id.in_(due_ids))
            .order_by(VivaSession.id.asc())
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        ).all()
    )
    changed = 0
    for viva in locked_vivas:
        if viva.state not in expirable or viva.assignment_id is None:
            continue
        assignment = assignments.get(viva.assignment_id)
        if assignment is None:
            continue
        accommodation = accommodations.get((viva.user_id, assignment.id))
        if not _is_expirable_due(
            session,
            viva,
            assignment,
            accommodation,
            max_extra_by_assignment.get(assignment.id, 0),
            now,
        ):
            continue
        was_waiting = viva.state == "waiting"
        state_machine.transition(viva, "expired")
        if was_waiting:
            viva.queue_position = None
        viva.interrupted_at = None
        changed += 1

    return changed


def submit_overdue_vivas(session: Session, now: datetime) -> int:
    """Auto-submit started unfinished vivas after the grace period with 'incomplete' flag (§10).

    Closes only an open unanswered prompt turn (does not synthesize turns for unasked
    questions), bypasses finish_viva()'s 'all answered' gate, enqueues scoring, and
    skips sending email inside the tick savepoint (see docs/fix-later.md).
    """
    candidates = _unlocked_candidates_past_close(
        session,
        states=STARTED_UNFINISHED_STATES,
        now=now,
    )
    if not candidates:
        return 0

    assignments, accommodations, max_extra_by_assignment = _load_context(session, candidates)
    overdue_ids: list[uuid.UUID] = []
    for viva in candidates:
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
        if now >= grace_deadline:
            overdue_ids.append(viva.id)
    if not overdue_ids:
        return 0

    locked_vivas = list(
        session.scalars(
            select(VivaSession)
            .where(VivaSession.id.in_(overdue_ids))
            .order_by(VivaSession.id.asc())
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        ).all()
    )
    changed = 0
    for viva in locked_vivas:
        # Re-read state and deadline after acquiring FOR UPDATE so a viva finished or
        # extended concurrently is skipped.
        if viva.state not in STARTED_UNFINISHED_STATES or viva.assignment_id is None:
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
        viva.interrupted_at = None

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


def release_interrupted_queue_places(session: Session, now: datetime) -> int:
    """Release concurrency slots held by interrupted vivas for 10+ minutes and
    promote waiting vivas into any open slots (M19, design §18).

    Pre-checks assignments without locking so assignments with no expired holds
    and no free places are never locked while the rest of `run_tick()` runs.
    Canonical lock order on due assignments: Assignment (id ASC) -> VivaSession (id ASC),
    both with `skip_locked=True`. Safe to run twice.

    A viva whose student isn't back since staff continued it has no tab token. Its place
    opens after 10 minutes too, but it keeps `interrupted_at`: attach_tab() needs it to
    give back the time they were away.
    """
    cutoff = viva_queue.interrupted_hold_cutoff(now)
    stale_assignment_ids = {
        aid
        for aid in session.scalars(
            select(VivaSession.assignment_id)
            .where(
                VivaSession.is_practice.is_(False),
                VivaSession.assignment_id.is_not(None),
                VivaSession.state == "interrupted",
                VivaSession.interrupted_at.is_not(None),
                VivaSession.interrupted_at <= cutoff,
                VivaSession.active_tab_token.is_not(None),
            )
            .distinct()
        ).all()
        if aid is not None
    }
    waiting_assignment_ids = {
        aid
        for aid in session.scalars(
            select(VivaSession.assignment_id)
            .where(
                VivaSession.is_practice.is_(False),
                VivaSession.assignment_id.is_not(None),
                VivaSession.state == "waiting",
            )
            .distinct()
        ).all()
        if aid is not None
    }
    candidate_ids = stale_assignment_ids | waiting_assignment_ids
    if not candidate_ids:
        return 0

    # Check waiting-only assignments without taking any row locks: only lock an
    # assignment if it has a stale 10-minute hold to clear OR a free concurrency slot.
    due_ids = set(stale_assignment_ids)
    waiting_only_ids = sorted(waiting_assignment_ids - stale_assignment_ids)
    if waiting_only_ids:
        waiting_assignments = list(
            session.scalars(
                select(Assignment)
                .where(Assignment.id.in_(waiting_only_ids))
                .execution_options(populate_existing=True)
            ).all()
        )
        for assignment in waiting_assignments:
            cap = assignment_cap(assignment)
            active_slots = count_active_slots(session, assignment.id, now)
            if viva_queue.available_slots(cap, active_slots) > 0:
                due_ids.add(assignment.id)

    if not due_ids:
        return 0

    changed = 0
    for assignment_id in sorted(due_ids):
        assignment = session.scalar(
            select(Assignment)
            .where(Assignment.id == assignment_id)
            .with_for_update(skip_locked=True, key_share=True)
            .execution_options(populate_existing=True)
        )
        if assignment is None:
            continue

        stale_interrupted = list(
            session.scalars(
                select(VivaSession)
                .where(
                    VivaSession.assignment_id == assignment.id,
                    VivaSession.is_practice.is_(False),
                    VivaSession.state == "interrupted",
                    VivaSession.interrupted_at.is_not(None),
                    VivaSession.interrupted_at <= cutoff,
                    VivaSession.active_tab_token.is_not(None),
                )
                .order_by(VivaSession.id.asc())
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)
            ).all()
        )
        for viva in stale_interrupted:
            viva.interrupted_at = None
            changed += 1

        promoted = reconcile_queue(session, assignment, now=now, skip_locked=True)
        changed += promoted

    return changed
