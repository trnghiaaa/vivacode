"""Hot-spot scoring, filtering, 30% shared fallback, and picking (M5)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from vivacode.analysis.blame import OWNERSHIP_THRESHOLD
from vivacode.analysis.complexity import is_statically_eligible
from vivacode.analysis.functions import ExtractedUnit

MIN_HOTSPOTS = 4
MAX_HOTSPOTS = 6
SHARED_FALLBACK_THRESHOLD = Decimal("0.3000")

_SCORE_QUANT = Decimal("0.001")
_ZERO_SCORE = Decimal("0.000")
_ONE_SCORE = Decimal("1.000")


@dataclass(frozen=True, slots=True)
class HotspotWeights:
    """Relative signal weights for M5 hot-spot scoring."""

    complexity: float = 1.0
    lines: float = 1.0
    churn: float = 1.0
    late_commit: float = 1.0
    ownership: float = 1.0


@dataclass(frozen=True, slots=True)
class HotspotUnitInput:
    """In-memory representation of a FunctionUnit and its ownership shares for scoring."""

    unit_id: uuid.UUID | None
    file_path: str
    language: str
    kind: str
    best_effort: bool
    name: str
    start_line: int
    end_line: int
    complexity: int | None
    churn: int
    late_commit: bool
    source_lines: Sequence[str]
    shares: Mapping[uuid.UUID, Decimal]
    claimed_by: frozenset[uuid.UUID] = frozenset()


@dataclass(frozen=True, slots=True)
class PickedHotSpot:
    """One chosen hot spot for a student, ready to persist or return in unit tests."""

    unit_id: uuid.UUID | None
    user_id: uuid.UUID
    file_path: str
    name: str
    kind: str
    best_effort: bool
    start_line: int
    end_line: int
    score: Decimal
    rank: int
    signals: dict[str, Any]
    late_commit: bool


@dataclass(frozen=True, slots=True)
class LowContributionFlag:
    """Low-contribution flag emitted when a student has <4 candidates after 30% fallback."""

    user_id: uuid.UUID
    detail: str


@dataclass(frozen=True, slots=True)
class HotspotSelectionResult:
    """All picked hot spots and low-contribution flags for a repository."""

    hotspots: list[PickedHotSpot]
    low_contribution_flags: list[LowContributionFlag]


@dataclass(frozen=True, slots=True)
class _Candidate:
    unit: HotspotUnitInput
    line_count: int
    share: Decimal
    shared: bool


@dataclass(frozen=True, slots=True)
class _ScoredCandidate:
    candidate: _Candidate
    score: Decimal
    signals: dict[str, Any]


def _scale_value(value: int, values: Sequence[int]) -> float:
    lo = min(values)
    hi = max(values)
    if hi == lo:
        return 1.0 if hi > 0 else 0.0
    return (value - lo) / (hi - lo)


def _is_owned_by_any(unit: HotspotUnitInput) -> bool:
    if unit.claimed_by:
        return True
    return any(share >= OWNERSHIP_THRESHOLD for share in unit.shares.values())


def _is_eligible_unit(unit: HotspotUnitInput) -> bool:
    extracted = ExtractedUnit(
        file_path=unit.file_path,
        language=unit.language,
        kind=unit.kind,  # type: ignore[arg-type]
        best_effort=unit.best_effort,
        name=unit.name,
        start_line=unit.start_line,
        end_line=unit.end_line,
    )
    return is_statically_eligible(extracted, unit.source_lines)


def _sort_key(item: _ScoredCandidate) -> tuple[Any, ...]:
    unit = item.candidate.unit
    return (
        -item.score,
        -item.candidate.line_count,
        -unit.churn,
        unit.file_path,
        unit.start_line,
        unit.name,
    )


def _score_candidates(
    candidates: Sequence[_Candidate],
    weights: HotspotWeights,
) -> list[_ScoredCandidate]:
    line_vals = [cand.line_count for cand in candidates]
    churn_vals = [cand.unit.churn for cand in candidates]
    cc_vals = [cand.unit.complexity for cand in candidates if cand.unit.complexity is not None]

    scored: list[_ScoredCandidate] = []
    for cand in candidates:
        unit = cand.unit
        terms: list[tuple[float, float]] = [
            (weights.lines, _scale_value(cand.line_count, line_vals)),
            (weights.churn, _scale_value(unit.churn, churn_vals)),
            (weights.late_commit, 1.0 if unit.late_commit else 0.0),
            (weights.ownership, float(cand.share)),
        ]
        if unit.complexity is not None and cc_vals:
            terms.append((weights.complexity, _scale_value(unit.complexity, cc_vals)))

        weight_sum = sum(weight for weight, _ in terms)
        raw_score = (
            sum(weight * val for weight, val in terms) / weight_sum if weight_sum > 0 else 0.0
        )
        score = min(
            _ONE_SCORE,
            max(
                _ZERO_SCORE, Decimal(str(raw_score)).quantize(_SCORE_QUANT, rounding=ROUND_HALF_UP)
            ),
        )
        signals: dict[str, Any] = {
            "complexity": unit.complexity,
            "lines": cand.line_count,
            "churn": unit.churn,
            "late_commit": unit.late_commit,
            "shared": cand.shared,
            "ownership": round(float(cand.share), 4),
        }
        scored.append(_ScoredCandidate(candidate=cand, score=score, signals=signals))

    scored.sort(key=_sort_key)
    return scored


def _pick_for_student(
    student_id: uuid.UUID,
    eligible_units: Sequence[HotspotUnitInput],
    weights: HotspotWeights,
) -> tuple[list[PickedHotSpot], LowContributionFlag | None]:
    owned_candidates: list[_Candidate] = []
    shared_candidates: list[_Candidate] = []

    for unit in eligible_units:
        share = unit.shares.get(student_id, Decimal("0"))
        line_count = unit.end_line - unit.start_line + 1
        if share >= OWNERSHIP_THRESHOLD or student_id in unit.claimed_by:
            owned_candidates.append(
                _Candidate(unit=unit, line_count=line_count, share=share, shared=False)
            )
        elif not _is_owned_by_any(unit) and share >= SHARED_FALLBACK_THRESHOLD:
            shared_candidates.append(
                _Candidate(unit=unit, line_count=line_count, share=share, shared=True)
            )

    candidates = list(owned_candidates)
    if len(owned_candidates) < MIN_HOTSPOTS:
        candidates.extend(shared_candidates)

    low_flag: LowContributionFlag | None = None
    if len(candidates) < MIN_HOTSPOTS:
        detail = (
            "No suitable functions found for this student in the repository."
            if not candidates
            else f"Only {len(candidates)} suitable functions found for this student (fewer than 4)."
        )
        low_flag = LowContributionFlag(user_id=student_id, detail=detail)

    if not candidates:
        return [], low_flag

    scored = _score_candidates(candidates, weights)
    target_count = min(len(scored), MAX_HOTSPOTS)
    picked = list(scored[:target_count])

    if target_count >= 2 and len({item.candidate.unit.file_path for item in picked}) == 1:
        primary_file = picked[0].candidate.unit.file_path
        alt = next(
            (
                item
                for item in scored[target_count:]
                if item.candidate.unit.file_path != primary_file
            ),
            None,
        )
        if alt is not None:
            picked[-1] = alt
            picked.sort(key=_sort_key)

    hotspots = [
        PickedHotSpot(
            unit_id=item.candidate.unit.unit_id,
            user_id=student_id,
            file_path=item.candidate.unit.file_path,
            name=item.candidate.unit.name,
            kind=item.candidate.unit.kind,
            best_effort=item.candidate.unit.best_effort,
            start_line=item.candidate.unit.start_line,
            end_line=item.candidate.unit.end_line,
            score=item.score,
            rank=index,
            signals=item.signals,
            late_commit=item.candidate.unit.late_commit,
        )
        for index, item in enumerate(picked, start=1)
    ]
    return hotspots, low_flag


def pick_repository_hotspots(
    *,
    student_ids: Sequence[uuid.UUID],
    units: Sequence[HotspotUnitInput],
    weights: HotspotWeights | None = None,
) -> HotspotSelectionResult:
    """Select M5 hot spots and `low_contribution` flags for every student in a team."""
    active_weights = weights or HotspotWeights()
    eligible_units = [unit for unit in units if _is_eligible_unit(unit)]

    all_hotspots: list[PickedHotSpot] = []
    all_flags: list[LowContributionFlag] = []
    for student_id in student_ids:
        picked, low_flag = _pick_for_student(student_id, eligible_units, active_weights)
        all_hotspots.extend(picked)
        if low_flag is not None:
            all_flags.append(low_flag)

    return HotspotSelectionResult(hotspots=all_hotspots, low_contribution_flags=all_flags)
