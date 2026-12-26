"""Concurrency-cap counting and FIFO waiting-room reconciliation (M19, PBI-34).

Kept separate from `services/vivas.py` so `assignments`, `courses`, `viva_expiry`
and `vivas` can all promote/compact an assignment's queue without circular imports.
Callers that mutate the queue MUST hold `FOR UPDATE` on the `Assignment` row
before locking any `VivaSession` rows (canonical lock order: Assignment -> VivaSession).
"""

import uuid
from datetime import datetime

from sqlalchemy import func, select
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

    Rules (design §10, M19):
    - `interrupted`: holds a slot for 10 minutes after `interrupted_at`.
    - Active state with no Turn yet (newly started or promoted): holds a slot for
      `PROMOTED_CLAIM_WINDOW` (2 minutes since `started_at`).
    - Active state with an open unanswered prompt: holds a slot until 10 minutes
      after that prompt's `answer_deadline` (falling back to `shown_at` / `created_at`).
    - Active state with all prompts answered (e.g. `deciding`): holds a slot for
      10 minutes after the latest activity (`max(turn timestamps, viva.updated_at)`).
    """
    session.flush()
    active_states = (*viva_queue.SLOT_HOLDING_ACTIVE_STATES, "interrupted")
    viva_rows = session.execute(
        select(
            VivaSession.id,
            VivaSession.state,
            VivaSession.started_at,
            VivaSession.interrupted_at,
            VivaSession.updated_at,
        ).where(
            VivaSession.assignment_id == assignment_id,
            VivaSession.is_practice.is_(False),
            VivaSession.state.in_(active_states),
        )
    ).all()
    if not viva_rows:
        return 0

    non_interrupted_ids = [row.id for row in viva_rows if row.state != "interrupted"]
    turns_by_session: dict[uuid.UUID, list[object]] = {sid: [] for sid in non_interrupted_ids}
    if non_interrupted_ids:
        turn_rows = session.execute(
            select(
                Turn.session_id,
                Turn.id,
                Turn.kind,
                Turn.reply_to_turn_id,
                Turn.answer_deadline,
                Turn.shown_at,
                Turn.created_at,
                Turn.updated_at,
            )
            .where(Turn.session_id.in_(non_interrupted_ids))
            .order_by(Turn.session_id.asc(), Turn.seq.asc())
        ).all()
        for t in turn_rows:
            turns_by_session[t.session_id].append(t)

    count = 0
    for row in viva_rows:
        session_turns = turns_by_session.get(row.id, [])
        has_turns = bool(session_turns)
        open_prompt_deadline: datetime | None = None
        last_activity_at: datetime | None = None
        if has_turns:
            answered_ids = {
                t.reply_to_turn_id
                for t in session_turns
                if t.kind == "answer" and t.reply_to_turn_id is not None
            }
            open_prompt = next(
                (
                    t
                    for t in reversed(session_turns)
                    if t.kind in ("question", "follow_up") and t.id not in answered_ids
                ),
                None,
            )
            if open_prompt is not None:
                open_prompt_deadline = (
                    open_prompt.answer_deadline or open_prompt.shown_at or open_prompt.created_at
                )
            else:
                activity_times = [
                    ts
                    for ts in (
                        *(t.updated_at for t in session_turns),
                        *(t.created_at for t in session_turns),
                        row.updated_at,
                        row.started_at,
                    )
                    if ts is not None
                ]
                if activity_times:
                    last_activity_at = max(activity_times)

        if viva_queue.session_holds_slot(
            state=row.state,
            started_at=row.started_at,
            interrupted_at=row.interrupted_at,
            has_turns=has_turns,
            open_prompt_deadline=open_prompt_deadline,
            last_activity_at=last_activity_at,
            now=now,
        ):
            count += 1
    return count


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
