"""Pydantic response schemas for M5 hot spots and analysis flags (L8)."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel

AnalysisFlagType = Literal[
    "commit_mismatch",
    "late_push",
    "instruction_comment",
    "low_contribution",
]


class HotSpotSignals(BaseModel):
    """Signal breakdown shown on L8 beside each hot spot."""

    complexity: int | None
    lines: int
    churn: int
    late_commit: bool
    shared: bool
    ownership: float


class HotSpot(BaseModel):
    """One chosen hot spot for a student (GET /repositories/{id}/hotspots, M5)."""

    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    file_path: str
    start_line: int
    end_line: int
    score: float
    rank: int
    signals: HotSpotSignals


class AnalysisFlag(BaseModel):
    """One pre-viva analysis flag (GET /repositories/{id}/flags, M4/M5)."""

    id: uuid.UUID
    type: AnalysisFlagType
    user_id: uuid.UUID | None
    file_path: str | None
    line: int | None
    detail: str
