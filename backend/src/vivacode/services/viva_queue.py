"""Concurrency-cap counting and FIFO waiting-room reconciliation (M19, PBI-34).

Kept separate from `services/vivas.py` so `assignments`, `courses`, `viva_expiry`
and `vivas` can all promote/compact an assignment's queue without circular imports.
Callers that mutate the queue MUST hold `FOR UPDATE` on the `Assignment` row
before locking any `VivaSession` rows (canonical lock order: Assignment -> VivaSession).
"""

import uuid
from datetime import datetime

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session

from vivacode.models import Accommodation, Assignment, Turn, VivaSession
from vivacode.viva import deadlines, state_machine
from vivacode.viva import queue as viva_queue
from vivacode.viva.timing import Timings

DEFAULT_CONCURRENCY_CAP = 4


def assignment_cap(assignment: Assignment) -> int:
    """Read the assignment's concurrency cap (default 4, M19)."""
    raw = (assignment.settings or {}).get("concurrency_cap", DEFAULT_CONCURRENCY_CAP)
    return max(1, int(raw))


def count_active_slots(session: Session, assignment_id: uuid.UUID, now: datetime) -> int:
    """Count non-practice vivas currently holding a concurrency slot for `assignment_id`.

    A `question_shown` viva with no Turn yet (for example, just promoted from `waiting`)
    holds a slot only during `PROMOTED_CLAIM_WINDOW` (2 minutes since `started_at`) so an
    abandoned waiting-room tab cannot block the assignment until grace expiry.
    """
    session.flush()
    interrupted_cutoff = viva_queue.interrupted_hold_cutoff(now)
    claim_cutoff = viva_queue.promoted_claim_cutoff(now)
    has_any_turn = exists().where(Turn.session_id == VivaSession.id)
    return int(
        session.scalar(
            select(func.count(VivaSession.id)).where(
                VivaSession.assignment_id == assignment_id,
                VivaSession.is_practice.is_(False),
                or_(
                    VivaSession.state.in_(viva_queue.SLOT_HOLDING_POST_TURN_STATES),
                    and_(
                        VivaSession.state == "question_shown",
                        or_(
                            has_any_turn,
                            and_(
                                VivaSession.started_at.is_not(None),
                                VivaSession.started_at > claim_cutoff,
                            ),
                        ),
                    ),
                    and_(
                        VivaSession.state == "interrupted",
                        VivaSession.interrupted_at.is_not(None),
                        VivaSession.interrupted_at > interrupted_cutoff,
                    ),
                ),
            )
        )
        or 0
    )


def count_waiting(session: Session, assignment_id: uuid.UUID) -> int:
    """Count non-practice vivas currently waiting in `assignment_id`'s queue."""
    session.flush()
    return int(
        session.scalar(
            select(func.count(VivaSession.id)).where(
                VivaSession.assignment_id == assignment_id,
                VivaSession.is_practice.is_(False),
                VivaSession.state == "waiting",
            )
        )
        or 0
    )


def _effective_closes_at(
    viva: VivaSession,
    assignment: Assignment,
    accommodation: Accommodation | None,
) -> datetime:
    if viva.deadline_override is not None:
        return viva.deadline_override
    if accommodation is not None and accommodation.extended_until is not None:
        return accommodation.extended_until
    return assignment.viva_closes_at


def reconcile_queue(
    session: Session,
    assignment: Assignment,
    *,
    now: datetime,
    skip_locked: bool = False,
) -> int:
    """Promote FIFO waiting vivas into open slots and compact remaining positions.

    Precondition: caller already holds `FOR UPDATE` on `assignment`. Never commits.
    Locks waiting `VivaSession` rows in `id ASC` order (passing `skip_locked=True`
    from the scheduled tick), expires any waiting viva past its grace deadline so
    it cannot block students behind it, promotes up to
    `available_slots(cap, active_slots)` eligible vivas (`waiting -> question_shown`,
    clearing `queue_position` and setting `started_at = now` so waiting time does not
    count toward viva duration), and compacts remaining positions to `1..k`.
    Returns the number of vivas promoted to `question_shown`.
    """
    session.flush()
    waiting_vivas = list(
        session.scalars(
            select(VivaSession)
            .where(
                VivaSession.assignment_id == assignment.id,
                VivaSession.is_practice.is_(False),
                VivaSession.state == "waiting",
            )
            .order_by(VivaSession.id.asc())
            .with_for_update(skip_locked=skip_locked)
            .execution_options(populate_existing=True)
        ).all()
    )
    if not waiting_vivas:
        return 0

    waiting_vivas.sort(
        key=lambda v: (
            v.queue_position is None,
            v.queue_position if v.queue_position is not None else 0,
            v.created_at,
            v.id,
        )
    )

    user_ids = [v.user_id for v in waiting_vivas]
    accommodations = {
        acc.user_id: acc
        for acc in session.scalars(
            select(Accommodation).where(
                Accommodation.assignment_id == assignment.id,
                Accommodation.user_id.in_(user_ids),
            )
        ).all()
    }
    max_extra_pct = int(
        session.scalar(
            select(func.max(Accommodation.extra_time_pct)).where(
                Accommodation.assignment_id == assignment.id
            )
        )
        or 0
    )
    timings = Timings.from_settings(assignment.settings)

    eligible: list[VivaSession] = []
    for viva in waiting_vivas:
        closes_at = _effective_closes_at(viva, assignment, accommodations.get(viva.user_id))
        grace_deadline = deadlines.viva_grace_deadline(
            closes_at,
            timings,
            max_extra_time_pct=max_extra_pct,
        )
        if now >= grace_deadline:
            state_machine.transition(viva, "expired")
            viva.queue_position = None
            viva.interrupted_at = None
        else:
            eligible.append(viva)

    if not eligible:
        return 0

    cap = assignment_cap(assignment)
    active_slots = count_active_slots(session, assignment.id, now)
    slots_to_fill = viva_queue.available_slots(cap, active_slots)

    promoted = 0
    for viva in eligible[:slots_to_fill]:
        state_machine.transition(viva, "question_shown")
        viva.queue_position = None
        viva.interrupted_at = None
        viva.started_at = now
        promoted += 1

    for pos, viva in enumerate(eligible[slots_to_fill:], start=1):
        viva.queue_position = pos

    return promoted
