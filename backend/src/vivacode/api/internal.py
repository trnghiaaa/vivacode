"""POST /api/v1/internal/tick: runs the scheduled tasks.

Design section 18 (Scheduled tasks) and guide 4.1.

Called every 15 minutes by .github/workflows/tick.yml, never by the browser, so it sits
outside the CSRF check and is left out of openapi.json. It is guarded by the
X-Cron-Secret header instead, and answers 404 when that does not match CRON_SECRET, so
the route looks like it does not exist.
"""

import secrets
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel

from vivacode.api.deps import AudioStorageDep, DbSession, MailerDep, get_app_settings
from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.tasks.tick import run_tick

router = APIRouter(prefix="/internal", tags=["internal"], include_in_schema=False)


class TaskResultOut(BaseModel):
    task: str
    ok: bool
    changed: int


class TickOut(BaseModel):
    tasks: list[TaskResultOut]


def _require_cron_secret(
    settings: Annotated[Settings, Depends(get_app_settings)],
    x_cron_secret: Annotated[str | None, Header()] = None,
) -> None:
    expected = settings.cron_secret.get_secret_value()
    given = x_cron_secret or ""
    if not expected or not secrets.compare_digest(given.encode(), expected.encode()):
        raise AppError("not_found", "Not found.")


@router.post("/tick", response_model=TickOut, dependencies=[Depends(_require_cron_secret)])
def tick(
    session: DbSession,
    storage: AudioStorageDep,
    settings: Annotated[Settings, Depends(get_app_settings)],
    mailer: MailerDep,
) -> TickOut:
    """Run every scheduled task once. Safe to call twice."""
    results = run_tick(
        session, datetime.now(UTC), storage=storage, settings=settings, mailer=mailer
    )
    return TickOut(tasks=[TaskResultOut(task=r.task, ok=r.ok, changed=r.changed) for r in results])
