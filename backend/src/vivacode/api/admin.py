from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends

from vivacode.api.deps import READ_ERRORS, DbSession, LecturerUser, get_app_settings
from vivacode.config import Settings
from vivacode.schemas.ai_usage import LLMUsageOut
from vivacode.services import ai_usage as ai_usage_service

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/llm-usage", response_model=LLMUsageOut, responses=READ_ERRORS)
def get_llm_usage(
    _user: LecturerUser,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> LLMUsageOut:
    """AI use today per model against its daily limits, the last 14 days and recent
    errors (L12, S9). Lecturers only; it covers the whole site, not one course."""
    return ai_usage_service.get_llm_usage(session, settings, datetime.now(UTC))
