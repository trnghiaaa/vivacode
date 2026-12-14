"""Scheduled tasks run by POST /api/v1/internal/tick (design section 18, Scheduled tasks).

Render's free server sleeps, so no timer inside the backend can be trusted. A GitHub
Actions cron job (.github/workflows/tick.yml) calls the route every 15 minutes instead,
and that call also wakes the server.

Each owner adds their own task here with @tick_task("name"). A task gets the session and
the time of this tick, changes what is due, and returns how many rows it changed. It must
be safe to run twice, because a tick can be missed or repeated. Each task runs in its own
savepoint: one that fails is rolled back and logged, and the others still run.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete
from sqlalchemy.orm import Session

from vivacode.models import PasswordResetToken

logger = logging.getLogger(__name__)

TickTask = Callable[[Session, datetime], int]

_TASKS: dict[str, TickTask] = {}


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
    session: Session, now: datetime, tasks: dict[str, TickTask] | None = None
) -> list[TaskResult]:
    """Run every task once and commit; a failing task is rolled back on its own."""
    results: list[TaskResult] = []
    for name, task in (tasks if tasks is not None else _TASKS).items():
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
    logger.info(
        "Tick finished: %s",
        ", ".join(f"{r.task}={'ok' if r.ok else 'failed'}/{r.changed}" for r in results),
    )
    return results


# Tasks --------------------------------------------------------------------------------
# Still to add by their owners (design section 18): reminder and slot emails, expiring
# and submitting sessions after the window, releasing held queue places, practice audio,
# expired invites, and deleting courses past their retention date.


@tick_task("expired_password_reset_tokens")
def delete_expired_password_reset_tokens(session: Session, now: datetime) -> int:
    """Delete reset links past their 1-hour lifetime. A used link is never reused, and
    by then it has expired too, so this removes used ones as well."""
    result = session.execute(delete(PasswordResetToken).where(PasswordResetToken.expires_at < now))
    return result.rowcount or 0
