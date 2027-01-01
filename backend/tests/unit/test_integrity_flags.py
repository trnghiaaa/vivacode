"""Each integrity flag fires on its pattern and not otherwise (PBI-32, design section 6)."""

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from vivacode.viva.integrity import integrity_flags

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _answer(seq: int = 1, **fields: Any) -> Any:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "seq": seq,
        "kind": "answer",
        "question_id": uuid.uuid4(),
        "speech_start_ms": 2000,
        "longest_pause_ms": None,
        "no_answer": False,
        "silent": False,
        "needs_audio_review": False,
    }
    return SimpleNamespace(**(values | fields))


def _event(kind: str, turn_id: uuid.UUID | None = None, n: int = 0, **detail: Any) -> Any:
    return SimpleNamespace(type=kind, turn_id=turn_id, at=NOW + timedelta(seconds=n), detail=detail)


def _types(turns: list[Any], events: list[Any] | None = None, **kwargs: Any) -> list[str]:
    kwargs.setdefault("question_types", {})
    return [flag.type for flag in integrity_flags(turns, events or [], **kwargs)]


def _delays(*delays: int) -> list[Any]:
    return [_answer(seq, speech_start_ms=delay) for seq, delay in enumerate(delays, start=1)]


@pytest.mark.parametrize(
    ("delays", "flagged"),
    [
        ((2000, 10_001), True),
        ((2000, 10_000), False),  # not over 10 s
        ((8000, 15_000), False),  # not over twice this student's usual delay
        ((20_000, 2000, 2000), True),  # the first answer is compared with the rest
        ((20_000,), False),  # nothing to compare with
    ],
)
def test_slow_start(delays: tuple[int, ...], flagged: bool) -> None:
    assert ("slow_start" in _types(_delays(*delays))) is flagged


def test_baseline_is_the_median_of_earlier_answers() -> None:
    # Later slow answers don't hide an earlier one.
    turns = _delays(2000, 12_000, 30_000, 30_000)
    assert turns[1].id in {flag.turn_id for flag in integrity_flags(turns, [], {})}


def test_trace_questions_get_five_more_seconds() -> None:
    turns = _delays(2000, 14_000)
    types = {turns[1].question_id: "trace"}
    assert _types(turns, question_types=types) == []
    turns[1].speech_start_ms = 15_001
    assert _types(turns, question_types=types) == ["slow_start"]


def test_extra_time_scales_the_thresholds() -> None:
    turns = _delays(2000, 14_000)
    turns[1].longest_pause_ms = 11_000
    assert _types(turns) == ["slow_start", "long_pause"]
    assert _types(turns, extra_time_pct=50) == []


def test_long_pause_is_over_eight_seconds() -> None:
    assert _types([_answer(longest_pause_ms=8000)]) == []
    assert _types([_answer(longest_pause_ms=8001)]) == ["long_pause"]


def test_three_delays_make_a_pattern() -> None:
    turns = [_answer(seq, longest_pause_ms=9000) for seq in (1, 2, 3)]
    assert "delay_pattern" in _types(turns)
    assert "delay_pattern" not in _types(turns[:2])


def test_no_answer_covers_silence_but_not_failed_transcription() -> None:
    assert _types([_answer(no_answer=True)]) == ["no_answer"]
    assert _types([_answer(silent=True)]) == ["no_answer"]
    assert _types([_answer(silent=True, needs_audio_review=True)]) == []
    assert _types([_answer()]) == []


@pytest.mark.parametrize("kind", ["tab_hidden", "blur"])
def test_left_page_once_per_turn(kind: str) -> None:
    turn_id = uuid.uuid4()
    events = [_event(kind, turn_id), _event("blur", turn_id, 1)]
    flags = integrity_flags([], events, {})
    assert [(f.type, f.turn_id) for f in flags] == [("left_page", turn_id)]


def test_returning_to_the_page_is_not_leaving_it() -> None:
    assert _types([], [_event("tab_visible"), _event("focus")]) == []


def test_fullscreen_and_second_tab() -> None:
    events = [_event("fullscreen_exit"), _event("second_tab", n=1)]
    assert _types([], events) == ["left_fullscreen", "second_tab"]


def test_repeated_reloads_ignores_reloads_with_no_question_open() -> None:
    idle = _event("reload", counted=False)
    assert _types([], [_event("reload"), idle, idle]) == []
    assert _types([], [_event("reload"), _event("reload", n=1)]) == ["repeated_reloads"]
