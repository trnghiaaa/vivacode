"""Selection rules for a student's question pool (M8).

Pure functions, so the mix rules are unit-tested without a database. The
service in `services/question_approval.py` loads the pool and saves the result.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

QUESTION_TYPES: tuple[str, ...] = ("explain", "why", "what_if", "trace")
# A question without a hot spot (S8 manual questions) ranks after every hot spot.
UNRANKED = 1_000


@dataclass(frozen=True)
class Candidate:
    """A question that may be auto-selected: valid, not dropped, not seen."""

    id: uuid.UUID
    type: str
    difficulty: str
    # The hot spot's rank for this student (1 = best); UNRANKED when there is none.
    rank: int
    hotspot_id: uuid.UUID | None
    # Ties keep the pool's order (when the question was made).
    order: int


def type_counts(types: Iterable[str]) -> dict[str, int]:
    counts = Counter(types)
    return {question_type: counts.get(question_type, 0) for question_type in QUESTION_TYPES}


def fits_mix(types: Iterable[str], mix: Mapping[str, int]) -> bool:
    """True when the selected types match the assignment's mix exactly (M8)."""
    counts = type_counts(types)
    return all(
        counts[question_type] == mix.get(question_type, 0) for question_type in QUESTION_TYPES
    )


def auto_select(candidates: Iterable[Candidate], mix: Mapping[str, int]) -> list[uuid.UUID]:
    """Pick the questions that fill the mix, best-ranked first (M8 Auto-select).

    For each type, in the mix's order, it takes `mix[type]` questions one at a
    time. Each pick prefers, in this order: a difficulty this type has used
    least so far (M6 spreads difficulty evenly), a hot spot used least so far
    across the whole selection (so the viva covers more of the student's
    code), the best hot-spot rank, then the pool's order. When a type has too
    few candidates, all of them are taken and the mix stays short; the counter
    on L9 shows what is missing.
    """
    by_type: dict[str, list[Candidate]] = {question_type: [] for question_type in QUESTION_TYPES}
    for candidate in candidates:
        if candidate.type in by_type:
            by_type[candidate.type].append(candidate)

    chosen: list[uuid.UUID] = []
    hotspot_uses: Counter[uuid.UUID | None] = Counter()
    for question_type in QUESTION_TYPES:
        remaining = list(by_type[question_type])
        difficulty_uses: Counter[str] = Counter()
        for _ in range(min(mix.get(question_type, 0), len(remaining))):
            best = min(
                remaining,
                key=lambda c: (
                    difficulty_uses[c.difficulty],
                    hotspot_uses[c.hotspot_id] if c.hotspot_id is not None else 0,
                    c.rank,
                    c.order,
                ),
            )
            remaining.remove(best)
            difficulty_uses[best.difficulty] += 1
            if best.hotspot_id is not None:
                hotspot_uses[best.hotspot_id] += 1
            chosen.append(best.id)
    return chosen
