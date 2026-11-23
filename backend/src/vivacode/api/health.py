from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from vivacode.db import check_database_health, get_session


class HealthResponse(BaseModel):
    """Health check response schema."""

    status: Literal["ok", "error"]
    database: Literal["ok", "unreachable"]


router = APIRouter(tags=["health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    responses={503: {"model": HealthResponse}},
)
def health_check(
    session: Annotated[Session, Depends(get_session)],
) -> HealthResponse | JSONResponse:
    """Verify API and PostgreSQL connectivity."""
    if check_database_health(session):
        return HealthResponse(status="ok", database="ok")
    return JSONResponse(
        status_code=503,
        content=HealthResponse(status="error", database="unreachable").model_dump(),
    )
