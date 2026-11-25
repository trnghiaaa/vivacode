import logging
import threading
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session, sessionmaker

from vivacode.db import check_database_health, get_session_factory
from vivacode.errors import request_id_var

logger = logging.getLogger(__name__)

HEALTH_CHECK_TIMEOUT_SECONDS: float = 4.5
_health_probe_slots = threading.BoundedSemaphore(2)


class HealthResponse(BaseModel):
    """Health check response schema."""

    status: Literal["ok", "error"]
    database: Literal["ok", "unreachable"]


router = APIRouter(tags=["health"])


def _run_health_probe(
    session_factory: sessionmaker[Session],
    result_holder: list[bool],
    done: threading.Event,
    req_id: str | None,
) -> None:
    """Execute the DB health check in a dedicated session and release its slot."""
    token = request_id_var.set(req_id)
    session: Session | None = None
    try:
        try:
            session = session_factory()
            result_holder.append(check_database_health(session))
        except Exception:
            logger.exception("Unexpected error during database health check")
            result_holder.append(False)
        finally:
            if session is not None:
                session.close()
    finally:
        done.set()
        _health_probe_slots.release()
        request_id_var.reset(token)


@router.get(
    "/health",
    response_model=HealthResponse,
    responses={503: {"model": HealthResponse}},
)
def health_check() -> HealthResponse | JSONResponse:
    """Verify API and PostgreSQL connectivity within a bounded deadline."""
    deadline = HEALTH_CHECK_TIMEOUT_SECONDS
    if not _health_probe_slots.acquire(timeout=deadline):
        return JSONResponse(
            status_code=503,
            content=HealthResponse(status="error", database="unreachable").model_dump(),
        )

    session_factory = get_session_factory()
    req_id = request_id_var.get()
    done = threading.Event()
    result_holder: list[bool] = []
    thread = threading.Thread(
        target=_run_health_probe,
        args=(session_factory, result_holder, done, req_id),
        daemon=True,
    )
    try:
        thread.start()
    except Exception:
        _health_probe_slots.release()
        raise

    finished = done.wait(timeout=deadline)
    if finished and result_holder and result_holder[0]:
        return HealthResponse(status="ok", database="ok")
    return JSONResponse(
        status_code=503,
        content=HealthResponse(status="error", database="unreachable").model_dump(),
    )
