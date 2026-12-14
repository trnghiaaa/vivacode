"""Auto-select and the mix rule (M8), and reading the validator's latest result (M7)."""

import uuid
from collections import Counter

from vivacode.questions.selection import UNRANKED, Candidate, auto_select, fits_mix, type_counts
from vivacode.services.question_approval import validator_result

MIX = {"explain": 2, "why": 3, "what_if": 2, "trace": 1}


def _candidate(
    kind: str,
    difficulty: str = "medium",
    *,
    rank: int = 1,
    hotspot: uuid.UUID | None = None,
    order: int = 0,
) -> Candidate:
    return Candidate(
        id=uuid.uuid4(),
        type=kind,
        difficulty=difficulty,
        rank=rank,
        hotspot_id=hotspot,
        order=order,
    )


def _pool() -> list[Candidate]:
    kinds = ["explain"] * 3 + ["why"] * 4 + ["what_if"] * 3 + ["trace"] * 2
    difficulties = ["easy", "medium", "hard"] * 4
    return [
        _candidate(kind, difficulty, order=index)
        for index, (kind, difficulty) in enumerate(zip(kinds, difficulties, strict=True))
    ]


def test_fits_mix_needs_the_exact_count_of_each_type() -> None:
    assert fits_mix(["explain"] * 2 + ["why"] * 3 + ["what_if"] * 2 + ["trace"], MIX)
    assert not fits_mix(["explain"] * 3 + ["why"] * 2 + ["what_if"] * 2 + ["trace"], MIX)
    assert not fits_mix(["explain"] * 2 + ["why"] * 4 + ["what_if"] * 2 + ["trace"], MIX)
    assert not fits_mix([], MIX)


def test_type_counts_lists_every_type() -> None:
    assert type_counts(["why", "why"]) == {"explain": 0, "why": 2, "what_if": 0, "trace": 0}


def test_auto_select_full_pool_fits_the_mix() -> None:
    pool = _pool()
    chosen = auto_select(pool, MIX)

    by_id = {c.id: c for c in pool}
    assert len(chosen) == 8 and len(set(chosen)) == 8
    assert fits_mix((by_id[i].type for i in chosen), MIX)


def test_auto_select_follows_a_different_mix() -> None:
    mix = {"explain": 1, "why": 4, "what_if": 3, "trace": 0}
    pool = _pool()
    by_id = {c.id: c for c in pool}

    chosen = auto_select(pool, mix)

    assert Counter(by_id[i].type for i in chosen) == {"explain": 1, "why": 4, "what_if": 3}


def test_auto_select_spreads_difficulty_within_a_type() -> None:
    pool = [
        _candidate("why", "easy", order=0),
        _candidate("why", "easy", order=1),
        _candidate("why", "medium", order=2),
        _candidate("why", "hard", order=3),
    ]
    by_id = {c.id: c for c in pool}

    chosen = auto_select(pool, {"why": 3})

    assert sorted(by_id[i].difficulty for i in chosen) == ["easy", "hard", "medium"]


def test_auto_select_prefers_better_ranked_hot_spots_then_pool_order() -> None:
    first, second = uuid.uuid4(), uuid.uuid4()
    best = _candidate("explain", rank=1, hotspot=first, order=5)
    worse = _candidate("explain", rank=3, hotspot=second, order=0)
    unranked = _candidate("explain", rank=UNRANKED, order=1)

    assert auto_select([worse, unranked, best], {"explain": 1}) == [best.id]
    assert auto_select([worse, unranked], {"explain": 1}) == [worse.id]


def test_auto_select_spreads_questions_over_hot_spots() -> None:
    top, other = uuid.uuid4(), uuid.uuid4()
    pool = [
        _candidate("why", rank=1, hotspot=top, order=0),
        _candidate("why", rank=1, hotspot=top, order=1),
        _candidate("why", rank=2, hotspot=other, order=2),
    ]

    chosen = auto_select(pool, {"why": 2})

    assert chosen == [pool[0].id, pool[2].id]


def test_auto_select_short_of_a_type_takes_what_there_is() -> None:
    pool = [_candidate("trace"), _candidate("why"), _candidate("why")]
    by_id = {c.id: c for c in pool}

    chosen = auto_select(pool, MIX)

    assert Counter(by_id[i].type for i in chosen) == {"why": 2, "trace": 1}


def test_auto_select_ignores_unknown_types_and_empty_pools() -> None:
    assert auto_select([], MIX) == []
    assert auto_select([_candidate("riddle")], MIX) == []


def _check(try_number: int, check: str, ok: bool) -> dict[str, object]:
    return {"try_number": try_number, "check": check, "ok": ok, "detail": f"{check} ({try_number})"}


def test_validator_result_reads_the_latest_run() -> None:
    log = [
        _check(1, "file_exists", True),
        _check(1, "identifiers_exist", False),
        _check(2, "file_exists", True),
        _check(2, "identifiers_exist", True),
    ]
    assert validator_result(log).passed is True

    log.append(_check(3, "identifiers_exist", False))
    result = validator_result(log)
    assert (result.passed, result.message) == (False, "identifiers_exist (3)")


def test_validator_result_skips_markers_and_handles_an_empty_log() -> None:
    dropped = [_check(1, "file_exists", True), _check(2, "dropped", False)]
    assert validator_result(dropped).passed is True
    empty = validator_result([])
    assert empty.passed is False and empty.message
