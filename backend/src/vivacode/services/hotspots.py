"""Hot-spot DB recomputation and staff read queries (M5, L8)."""

from __future__ import annotations

import uuid
from collections import defaultdict
from decimal import Decimal
from typing import cast

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from vivacode.analysis.hotspots import (
    HotspotUnitInput,
    HotspotWeights,
    pick_repository_hotspots,
)
from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.models import (
    AnalysisFlag,
    Assignment,
    Authorship,
    Course,
    FunctionUnit,
    HotSpot,
    Repository,
    RepositoryFile,
    Team,
    TeamMember,
    User,
)
from vivacode.schemas.hotspots import AnalysisFlag as AnalysisFlagOut
from vivacode.schemas.hotspots import AnalysisFlagType, HotSpotSignals
from vivacode.schemas.hotspots import HotSpot as HotSpotOut
from vivacode.services.courses import Access, require_course_access


def _not_found() -> AppError:
    return AppError("not_found", "Not found.")


def _get_repo_context(
    session: Session,
    user: User,
    repository_id: uuid.UUID,
    access: Access,
) -> tuple[Repository, Team, Assignment, Course]:
    repo = session.get(Repository, repository_id)
    if repo is None:
        raise _not_found()
    team = session.get(Team, repo.team_id)
    if team is None:
        raise _not_found()
    assignment = session.get(Assignment, team.assignment_id)
    if assignment is None:
        raise _not_found()
    course, _ = require_course_access(
        session,
        user,
        session.get(Course, assignment.course_id),
        access,
    )
    return repo, team, assignment, course


def weights_from_settings(settings: Settings) -> HotspotWeights:
    """Build pure-domain HotspotWeights from typed Settings."""
    return HotspotWeights(
        complexity=settings.hotspot_weight_complexity,
        lines=settings.hotspot_weight_lines,
        churn=settings.hotspot_weight_churn,
        late_commit=settings.hotspot_weight_late_commit,
        ownership=settings.hotspot_weight_ownership,
    )


def recompute_repository_hotspots(
    session: Session,
    *,
    repository_id: uuid.UUID,
    team_id: uuid.UUID,
    settings: Settings,
) -> None:
    """Recompute `HotSpot` and the picker's `low_contribution` `AnalysisFlag` rows from the DB.

    Does not touch other `AnalysisFlag` types (`commit_mismatch`, `late_push`,
    `instruction_comment`), and never commits (caller owns the transaction).
    """
    member_ids = list(
        session.scalars(
            select(TeamMember.user_id)
            .where(TeamMember.team_id == team_id)
            .order_by(TeamMember.user_id.asc())
        ).all()
    )

    units = list(
        session.scalars(
            select(FunctionUnit)
            .where(FunctionUnit.repository_id == repository_id)
            .order_by(
                FunctionUnit.file_path.asc(),
                FunctionUnit.start_line.asc(),
                FunctionUnit.name.asc(),
            )
        ).all()
    )
    unit_ids = [unit.id for unit in units]

    if unit_ids:
        session.execute(delete(HotSpot).where(HotSpot.function_id.in_(unit_ids)))
    session.execute(
        delete(AnalysisFlag).where(
            AnalysisFlag.repository_id == repository_id,
            AnalysisFlag.type == "low_contribution",
            # The question-generation job's own flags stay (services/questions.py).
            AnalysisFlag.source == "analysis",
        )
    )
    session.flush()

    if not member_ids:
        return

    file_rows = session.execute(
        select(RepositoryFile.file_path, RepositoryFile.content).where(
            RepositoryFile.repository_id == repository_id,
            RepositoryFile.skip_reason.is_(None),
        )
    ).all()
    lines_by_path: dict[str, list[str]] = {
        path: content.split("\n") if content else [] for path, content in file_rows
    }

    shares_by_unit: dict[uuid.UUID, dict[uuid.UUID, Decimal]] = defaultdict(dict)
    claimed_by_unit: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    if unit_ids:
        auth_rows = session.execute(
            select(
                Authorship.function_id,
                Authorship.user_id,
                Authorship.share,
                Authorship.claimed,
            ).where(Authorship.function_id.in_(unit_ids))
        ).all()
        for function_id, user_id, share, claimed in auth_rows:
            shares_by_unit[function_id][user_id] = share
            if claimed:
                claimed_by_unit[function_id].add(user_id)

    unit_inputs = [
        HotspotUnitInput(
            unit_id=unit.id,
            file_path=unit.file_path,
            language=unit.language,
            kind=unit.kind,
            best_effort=unit.best_effort,
            name=unit.name,
            start_line=unit.start_line,
            end_line=unit.end_line,
            complexity=unit.complexity,
            churn=unit.churn,
            late_commit=unit.late_commit,
            source_lines=lines_by_path.get(unit.file_path, ()),
            shares=shares_by_unit.get(unit.id, {}),
            claimed_by=frozenset(claimed_by_unit.get(unit.id, ())),
        )
        for unit in units
    ]

    selection = pick_repository_hotspots(
        student_ids=member_ids,
        units=unit_inputs,
        weights=weights_from_settings(settings),
    )

    for picked in selection.hotspots:
        if picked.unit_id is None:
            raise RuntimeError(
                f"PickedHotSpot missing unit_id for {picked.file_path}#{picked.name}"
            )
        session.add(
            HotSpot(
                function_id=picked.unit_id,
                user_id=picked.user_id,
                score=picked.score,
                rank=picked.rank,
                signals=picked.signals,
                late_commit=picked.late_commit,
            )
        )

    for flag in selection.low_contribution_flags:
        session.add(
            AnalysisFlag(
                repository_id=repository_id,
                user_id=flag.user_id,
                type="low_contribution",
                file_path=None,
                line=None,
                detail=flag.detail,
            )
        )


def _require_analysed_repo(repo: Repository) -> None:
    if repo.analysed_at is None or repo.commit_sha is None or repo.commit_committed_at is None:
        raise AppError("conflict", "Repository has not been analysed yet.")


def list_repository_hotspots(
    session: Session,
    user: User,
    repository_id: uuid.UUID,
) -> list[HotSpotOut]:
    """GET /repositories/{id}/hotspots: chosen hot spots per student in deterministic order."""
    repo, _, _, _ = _get_repo_context(session, user, repository_id, "read")
    _require_analysed_repo(repo)

    rows = session.execute(
        select(HotSpot, FunctionUnit)
        .join(FunctionUnit, FunctionUnit.id == HotSpot.function_id)
        .where(FunctionUnit.repository_id == repo.id)
        .order_by(
            HotSpot.user_id.asc(),
            HotSpot.rank.asc(),
            FunctionUnit.file_path.asc(),
            FunctionUnit.start_line.asc(),
            HotSpot.id.asc(),
        )
    ).all()

    return [
        HotSpotOut(
            id=hs.id,
            user_id=hs.user_id,
            name=unit.name,
            file_path=unit.file_path,
            start_line=unit.start_line,
            end_line=unit.end_line,
            score=float(hs.score),
            rank=hs.rank,
            signals=HotSpotSignals.model_validate(hs.signals),
        )
        for hs, unit in rows
    ]


def list_repository_flags(
    session: Session,
    user: User,
    repository_id: uuid.UUID,
) -> list[AnalysisFlagOut]:
    """GET /repositories/{id}/flags: pre-viva analysis flags in deterministic order."""
    repo, _, _, _ = _get_repo_context(session, user, repository_id, "read")
    _require_analysed_repo(repo)

    flags = session.scalars(
        select(AnalysisFlag)
        .where(AnalysisFlag.repository_id == repo.id)
        .order_by(
            AnalysisFlag.type.asc(),
            AnalysisFlag.file_path.asc().nulls_last(),
            AnalysisFlag.line.asc().nulls_last(),
            AnalysisFlag.user_id.asc().nulls_last(),
            AnalysisFlag.id.asc(),
        )
    ).all()

    return [
        AnalysisFlagOut(
            id=flag.id,
            type=cast(AnalysisFlagType, flag.type),
            user_id=flag.user_id,
            file_path=flag.file_path,
            line=flag.line,
            detail=flag.detail,
        )
        for flag in flags
    ]
