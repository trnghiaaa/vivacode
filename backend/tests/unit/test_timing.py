"""Timing rules and derived values (design section 6, M13)."""

from typing import Any

import pytest
from pydantic import ValidationError

from vivacode.schemas.assignments import (
    AssignmentSettings,
    AssignmentSettingsPatch,
    TimingEstimateQuery,
)
from vivacode.viva import timing
from vivacode.viva.timing import Timings

DEFAULTS = Timings()
SHORTEST = Timings(
    thinking_seconds=0, answer_seconds=45, follow_ups_per_question=0, follow_ups_per_viva=0
)


# Ranges ----------------------------------------------------------------------------------


def _errors(**settings: Any) -> dict[str, str]:
    with pytest.raises(ValidationError) as exc:
        AssignmentSettings.model_validate(settings)
    return {".".join(str(p) for p in err["loc"]): err["msg"] for err in exc.value.errors()}


def test_settings_defaults_match_design_section_6() -> None:
    settings = AssignmentSettings()

    assert (settings.thinking_seconds, settings.answer_seconds) == (10, 90)
    assert (settings.follow_ups_per_question, settings.follow_ups_per_viva) == (2, 6)
    assert settings.concurrency_cap == 4
    assert settings.per_type_timings == {}
    assert settings.question_mix.model_dump() == {"explain": 2, "why": 3, "what_if": 2, "trace": 1}


@pytest.mark.parametrize(
    ("field", "low", "high"),
    [
        ("thinking_seconds", 0, 30),
        ("answer_seconds", 45, 120),
        ("follow_ups_per_question", 0, 2),
        ("follow_ups_per_viva", 0, 6),
        ("concurrency_cap", 1, 20),
    ],
)
def test_settings_range_edges_accepted_and_one_past_refused(
    field: str, low: int, high: int
) -> None:
    assert getattr(AssignmentSettings.model_validate({field: low}), field) == low
    assert getattr(AssignmentSettings.model_validate({field: high}), field) == high

    message = f"Must be between {low} and {high}."
    assert _errors(**{field: low - 1}) == {field: message}
    assert _errors(**{field: high + 1}) == {field: message}


def test_settings_per_type_timings_use_the_same_ranges() -> None:
    ok = AssignmentSettings.model_validate(
        {"per_type_timings": {"trace": {"thinking_seconds": 30, "answer_seconds": 45}}}
    )

    assert ok.per_type_timings["trace"].answer_seconds == 45
    assert _errors(per_type_timings={"trace": {"thinking_seconds": 31, "answer_seconds": 121}}) == {
        "per_type_timings.trace.thinking_seconds": "Must be between 0 and 30.",
        "per_type_timings.trace.answer_seconds": "Must be between 45 and 120.",
    }


def test_settings_slot_minutes_between_5_and_120() -> None:
    assert (
        AssignmentSettings.model_validate({"slots": {"slot_minutes": 120}}).slots.slot_minutes
        == 120
    )
    assert _errors(slots={"slot_minutes": 4}) == {
        "slots.slot_minutes": "Must be between 5 and 120."
    }
    assert _errors(slots={"slot_minutes": 121}) == {
        "slots.slot_minutes": "Must be between 5 and 120."
    }


def test_settings_question_mix_must_add_up_to_8() -> None:
    eight = {"explain": 8, "why": 0, "what_if": 0, "trace": 0}

    assert AssignmentSettings.model_validate({"question_mix": eight}).question_mix.explain == 8
    assert _errors(question_mix={"explain": 2, "why": 3, "what_if": 2, "trace": 2}) == {
        "question_mix": "The question mix must add up to 8; it adds up to 9."
    }
    assert _errors(question_mix={"explain": 1, "why": 3, "what_if": 2, "trace": 1}) == {
        "question_mix": "The question mix must add up to 8; it adds up to 7."
    }
    assert _errors(question_mix={"explain": 9, "why": -1, "what_if": 0, "trace": 0}) == {
        "question_mix.explain": "Must be between 0 and 8.",
        "question_mix.why": "Must be between 0 and 8.",
    }


def test_settings_patch_checks_ranges_but_not_the_partial_mix_total() -> None:
    patch = AssignmentSettingsPatch.model_validate({"question_mix": {"why": 2}})

    assert patch.model_dump(exclude_unset=True) == {"question_mix": {"why": 2}}
    with pytest.raises(ValidationError):
        AssignmentSettingsPatch.model_validate({"answer_seconds": 44})


def test_estimate_query_timings_optional_and_range_checked() -> None:
    assert TimingEstimateQuery().model_dump(exclude_none=True) == {}
    with pytest.raises(ValidationError):
        TimingEstimateQuery.model_validate({"thinking_seconds": 31})


# Read-aloud allowance --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("words", "seconds"),
    [(0, 3), (7, 3), (8, 4), (10, 4), (25, 10), (26, 11), (74, 30), (75, 30), (200, 30)],
)
def test_read_aloud_is_0_4_s_per_word_rounded_up_between_3_and_30(words: int, seconds: int) -> None:
    assert timing.read_aloud_seconds(words) == seconds


def test_word_count_splits_on_whitespace() -> None:
    assert timing.word_count("  Why does   charge()\nuse the order ID? ") == 7
    assert timing.word_count("") == 0


# Turn length and follow-ups --------------------------------------------------------------


def test_turn_is_read_aloud_thinking_answer_and_save() -> None:
    assert timing.turn_seconds(DEFAULTS) == 10 + 10 + 90 + 5
    assert timing.turn_seconds(DEFAULTS, read_aloud=30) == 30 + 10 + 90 + 5
    assert timing.turn_seconds(SHORTEST) == 10 + 0 + 45 + 5


def test_extra_time_stretches_only_thinking_and_answer_rounded_up() -> None:
    assert timing.with_extra_time(100, 25) == 125
    assert timing.with_extra_time(101, 50) == 152  # 151.5 rounded up
    assert timing.turn_seconds(DEFAULTS, extra_time_pct=50) == 10 + 150 + 5
    assert timing.turn_seconds(DEFAULTS, extra_time_pct=100) == 10 + 200 + 5


@pytest.mark.parametrize(
    ("per_question", "per_viva", "expected"),
    [(2, 6, 6), (0, 6, 0), (1, 6, 6), (2, 0, 0), (1, 3, 3)],
)
def test_max_follow_ups_is_per_viva_limit_capped_by_8_x_per_question(
    per_question: int, per_viva: int, expected: int
) -> None:
    timings = Timings(follow_ups_per_question=per_question, follow_ups_per_viva=per_viva)
    assert timing.max_follow_ups(timings) == expected


# Section 6 table, with default timings --------------------------------------------------


def test_default_timings_give_section_6_table_values() -> None:
    values = timing.estimate(DEFAULTS)

    assert values.turn_seconds == 115
    assert values.follow_ups == 6
    assert values.longest_seconds == 14 * 115
    assert values.longest_minutes == 27
    assert values.standard_minutes == 17
    assert values.slot_minutes == 30
    assert values.grace_minutes == 45
    assert values.suggested_cap == 4


def test_longest_possible_viva_is_under_40_minutes() -> None:
    assert timing.longest_possible_viva_seconds() == 14 * 165
    assert timing.longest_possible_viva_seconds() < 40 * 60


def test_longest_timings_estimate() -> None:
    values = timing.estimate(timing.LONGEST_TIMINGS)

    assert values.turn_seconds == 165
    assert values.longest_minutes == 39  # 38.5 rounded up
    assert values.standard_minutes == 24  # 1444 s
    assert values.slot_minutes == 40
    assert values.grace_minutes == 55  # 38.5 + 15 = 53.5, up to 55
    assert values.suggested_cap == 5


def test_shortest_timings_estimate() -> None:
    values = timing.estimate(SHORTEST)

    assert values.turn_seconds == 60
    assert values.follow_ups == 0
    assert values.longest_seconds == 8 * 60
    assert values.longest_minutes == 8
    assert values.standard_minutes == 5
    assert values.slot_minutes == 10
    assert values.grace_minutes == 25  # 8 + 15 = 23, up to 25
    assert values.suggested_cap == 2


def test_slot_and_grace_round_up_to_next_5_minutes_but_keep_exact_multiples() -> None:
    # 8 turns x 75 s = 600 s, exactly 10 minutes.
    exact = Timings(
        thinking_seconds=15, answer_seconds=45, follow_ups_per_question=0, follow_ups_per_viva=0
    )
    # One second more per turn: 608 s, just over 10 minutes.
    over = Timings(
        thinking_seconds=16, answer_seconds=45, follow_ups_per_question=0, follow_ups_per_viva=0
    )

    assert timing.longest_viva_seconds(exact) == 600
    assert (timing.slot_minutes(exact), timing.grace_minutes(exact)) == (10, 25)
    assert (timing.slot_minutes(over), timing.grace_minutes(over)) == (15, 30)


def test_grace_period_counts_the_largest_extra_time() -> None:
    # 14 x (10 + 150 + 5) = 2310 s = 38.5 min; + 15 = 53.5, up to 55.
    assert timing.grace_minutes(DEFAULTS, max_extra_time_pct=50) == 55
    assert timing.estimate(DEFAULTS, max_extra_time_pct=50).grace_minutes == 55
    # Extra time never changes the other values.
    assert timing.estimate(DEFAULTS, max_extra_time_pct=50).longest_minutes == 27


def test_standard_viva_is_about_62_percent_of_longest() -> None:
    for timings in (DEFAULTS, SHORTEST, timing.LONGEST_TIMINGS):
        longest = timing.longest_viva_seconds(timings)
        assert (
            0.60 * longest - 30
            <= timing.standard_viva_minutes(timings) * 60
            <= (0.65 * longest + 30)
        )


def test_suggested_cap_falls_as_turns_get_shorter_and_stays_in_range() -> None:
    caps = [
        timing.suggested_cap(Timings(thinking_seconds=0, answer_seconds=answer))
        for answer in range(45, 121)
    ]

    assert caps == sorted(caps)
    assert min(caps) >= 1
    assert max(caps) <= 20


def test_timings_from_stored_settings() -> None:
    stored = AssignmentSettings(thinking_seconds=5, follow_ups_per_viva=2).model_dump(mode="json")

    assert Timings.from_settings(stored) == Timings(
        thinking_seconds=5, answer_seconds=90, follow_ups_per_question=2, follow_ups_per_viva=2
    )
