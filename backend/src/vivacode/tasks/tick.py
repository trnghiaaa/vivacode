"""Scheduled tasks run by POST /api/v1/internal/tick (design section 18, Scheduled tasks).

Render's free server sleeps, so no timer inside the backend can be trusted. A GitHub
Actions cron job (.github/workflows/tick.yml) calls the route every 15 minutes instead,
and that call also wakes the server.

Each owner adds their own task here with @tick_task("name"). A task gets the session and
the time of this tick, changes what is due, and returns how many rows it changed. It must
be safe to run twice, because a tick can be missed or repeated. Each task runs in its own
savepoint: one that fails is rolled back and logged, and the others still run.

A task that deletes audio calls `audio_storage()`, which returns the store the route
passed to run_tick(), so tests and the app use the same store as their routes.

The AI usage warning (S9) is not a @tick_task: it sends email, and a slow mail server
would hold the row locks the tasks took on live vivas. run_tick() sends it after the
tasks are committed, and it commits after each email.
"""

import logging
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete
from sqlalchemy.orm import Session

from vivacode.config import Settings, get_settings
from vivacode.email import Mailer
from vivacode.models import Invite, PasswordResetToken
from vivacode.services import ai_usage, privacy, viva_expiry
from vivacode.storage import AudioStorage, build_audio_storage

logger = logging.getLogger(__name__)

TickTask = Callable[[Session, datetime], int]

_TASKS: dict[str, TickTask] = {}

_AUDIO_STORAGE: ContextVar[AudioStorage | None] = ContextVar("tick_audio_storage", default=None)


def audio_storage() -> AudioStorage:
    """The audio store for this tick: the one given to run_tick(), else the configured one."""
    return _AUDIO_STORAGE.get() or build_audio_storage(get_settings())


def tick_task(name: str) -> Callable[[TickTask], TickTask]:
    """Register a scheduled task under a unique name; tasks run in registration order."""

    def register(task: TickTask) -> TickTask:
        if name in _TASKS:
            raise ValueError(f"A tick task named {name!r} is already registered.")
        _TASKS[name] = task
        return task

    return register


def registered_tasks() -> dict[str, TickTask]:
    return dict(_TASKS)


@dataclass(frozen=True)
class TaskResult:
    task: str
    ok: bool
    changed: int


def run_tick(
    session: Session,
    now: datetime,
    tasks: dict[str, TickTask] | None = None,
    *,
    storage: AudioStorage | None = None,
    settings: Settings | None = None,
    mailer: Mailer | None = None,
) -> list[TaskResult]:
    """Run every task once and commit; a failing task is rolled back on its own.

    With `settings` and a `mailer`, the AI usage warnings go out after that commit."""
    token = _AUDIO_STORAGE.set(storage)
    try:
        results = _run_tasks(session, now, tasks if tasks is not None else _TASKS)
    finally:
        _AUDIO_STORAGE.reset(token)
    if settings is not None and mailer is not None:
        results.append(_send_ai_usage_warnings(session, now, settings, mailer))
    logger.info(
        "Tick finished: %s",
        ", ".join(f"{r.task}={'ok' if r.ok else 'failed'}/{r.changed}" for r in results),
    )
    return results


def _send_ai_usage_warnings(
    session: Session, now: datetime, settings: Settings, mailer: Mailer
) -> TaskResult:
    name = "ai_usage_warnings"
    try:
        sent = ai_usage.send_usage_warnings(session, settings, mailer, now)
    except Exception:
        session.rollback()
        logger.exception("Tick task %s failed", name)
        return TaskResult(task=name, ok=False, changed=0)
    return TaskResult(task=name, ok=True, changed=sent)


def _run_tasks(session: Session, now: datetime, tasks: dict[str, TickTask]) -> list[TaskResult]:
    results: list[TaskResult] = []
    for name, task in tasks.items():
        savepoint = session.begin_nested()
        try:
            changed = task(session, now)
            savepoint.commit()
        except Exception:
            savepoint.rollback()
            logger.exception("Tick task %s failed", name)
            results.append(TaskResult(task=name, ok=False, changed=0))
            continue
        results.append(TaskResult(task=name, ok=True, changed=changed))
    session.commit()
    return results


# Tasks --------------------------------------------------------------------------------
# Still to add by their owners (design section 18): reminder and slot emails, and
# practice audio (S1).


@tick_task("expired_password_reset_tokens")
def delete_expired_password_reset_tokens(session: Session, now: datetime) -> int:
    """Delete reset links past their 1-hour lifetime. A used link is never reused, and
    by then it has expired too, so this removes used ones as well."""
    result = session.execute(delete(PasswordResetToken).where(PasswordResetToken.expires_at < now))
    return result.rowcount or 0


@tick_task("expired_invites")
def delete_expired_invites(session: Session, now: datetime) -> int:
    """Delete unaccepted invites past their expiry (design §18). Accepted invites
    (used_at IS NOT NULL) are kept for L3 metadata and old accepted links."""
    result = session.execute(
        delete(Invite).where(Invite.used_at.is_(None), Invite.expires_at <= now)
    )
    return result.rowcount or 0


@tick_task("expire_unstarted_vivas")
def expire_unstarted_vivas(session: Session, now: datetime) -> int:
    """Expire opened unstarted vivas after window close, and waiting vivas after grace."""
    return viva_expiry.expire_unstarted_vivas(session, now)


@tick_task("submit_overdue_vivas")
def submit_overdue_vivas(session: Session, now: datetime) -> int:
    """Submit started unfinished vivas after the grace period with an 'incomplete' flag."""
    return viva_expiry.submit_overdue_vivas(session, now)


@tick_task("release_interrupted_queue_places")
def release_interrupted_queue_places(session: Session, now: datetime) -> int:
    """Release places held by interrupted vivas for 10+ minutes and promote waiting vivas."""
    return viva_expiry.release_interrupted_queue_places(session, now)


@tick_task("course_retention")
def delete_courses_past_retention(session: Session, now: datetime) -> int:
    """Delete the vivas, audio, questions and repository analysis of every course whose
    retention date has come (design section 15). The course and its people stay."""
    return privacy.delete_expired_course_data(session, now, audio_storage())
