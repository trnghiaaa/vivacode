"""Timing rules and the values derived from them (design section 6, M13).

Pure functions with no database access, shared by the timing estimate on
Assignment settings (L6) and the viva code that sets each turn's deadline.
Every value is in whole seconds or whole minutes, worked out with integer
arithmetic so the same timings always give the same numbers.
"""

from dataclasses import dataclass
from typing import Any

QUESTIONS_PER_VIVA = 8

# Allowed ranges, inclusive (design section 6; section 11, Assignment.settings).
THINKING_SECONDS_RANGE = (0, 30)
ANSWER_SECONDS_RANGE = (45, 120)
FOLLOW_UPS_PER_QUESTION_RANGE = (0, 2)
FOLLOW_UPS_PER_VIVA_RANGE = (0, 6)
QUESTION_MIX_COUNT_RANGE = (0, QUESTIONS_PER_VIVA)
CONCURRENCY_CAP_RANGE = (1, 20)
# The lower limit applies always; while slot booking is on, slots must also be
# at least slot_minutes() long (section 6, slot length).
SLOT_MINUTES_RANGE = (5, 120)

# Read-aloud allowance: 0.4 seconds per word of the question, 3 to 30 seconds
# (section 6, "How one question runs", step 2). Kept as 2 seconds per 5 words.
_READ_ALOUD_SECONDS_PER_5_WORDS = 2
READ_ALOUD_MIN_SECONDS = 3
READ_ALOUD_MAX_SECONDS = 30

# The estimate has no question text, so it uses the allowance of a typical
# 25-word question, as the section 6 table does (115 s turn = 10 + 10 + 90 + 5).
# A viva of long questions can take up to 14 x 20 s longer; the 15-minute grace
# margin covers that.
TYPICAL_READ_ALOUD_SECONDS = 10

# Time to upload, save and transcribe each answer (section 6 table).
SAVE_SECONDS = 5

# A standard viva is about 60-65% of the longest (section 6 table): 5/8.
_STANDARD_SHARE = (5, 8)

GRACE_MARGIN_MINUTES = 15
_ROUND_UP_MINUTES = 5

# Suggested concurrency cap (M19): the provider's tokens-per-minute limit over
# the tokens one live viva uses per minute. Groq's free tier allows 8,000-12,000
# tokens a minute (M19); one follow-up decision costs about 15,000 tokens over
# at least 8 calls (section 9, free-tier budget), so about 1,875 a call, one call
# per turn. Only half the limit is used, leaving room for retries and other
# calls. With the default timings this gives 4, as M19 and section 6 say.
PROVIDER_TOKENS_PER_MINUTE = 8_000
_TOKENS_PER_MINUTE_SHARE = (1, 2)
TOKENS_PER_FOLLOW_UP_CALL = 1_875


@dataclass(frozen=True, slots=True)
class Timings:
    """The settings that decide how long a viva can take."""

    thinking_seconds: int = 10
    answer_seconds: int = 90
    follow_ups_per_question: int = 2
    follow_ups_per_viva: int = 6

    @classmethod
    def from_settings(cls, settings: dict[str, Any]) -> "Timings":
        """Read the timings from a stored Assignment.settings dictionary."""
        return cls(
            thinking_seconds=settings["thinking_seconds"],
            answer_seconds=settings["answer_seconds"],
            follow_ups_per_question=settings["follow_ups_per_question"],
            follow_ups_per_viva=settings["follow_ups_per_viva"],
        )


# The longest timings a lecturer can set (section 6, "Longest possible viva").
LONGEST_TIMINGS = Timings(
    thinking_seconds=THINKING_SECONDS_RANGE[1],
    answer_seconds=ANSWER_SECONDS_RANGE[1],
    follow_ups_per_question=FOLLOW_UPS_PER_QUESTION_RANGE[1],
    follow_ups_per_viva=FOLLOW_UPS_PER_VIVA_RANGE[1],
)


@dataclass(frozen=True, slots=True)
class Estimate:
    """What a set of timings leads to (section 6 table; L6 live estimate)."""

    turn_seconds: int
    follow_ups: int
    longest_seconds: int
    longest_minutes: int
    standard_minutes: int
    slot_minutes: int
    grace_minutes: int
    suggested_cap: int


def _ceil_div(numerator: int, denominator: int) -> int:
    return -(-numerator // denominator)


def _round_up_to_5_minutes(seconds: int) -> int:
    step = _ROUND_UP_MINUTES * 60
    return _ceil_div(seconds, step) * _ROUND_UP_MINUTES


def word_count(text: str) -> int:
    return len(text.split())


def read_aloud_seconds(words: int) -> int:
    """The read-aloud allowance for a question of `words` words, rounded up to a second."""
    seconds = _ceil_div(words * _READ_ALOUD_SECONDS_PER_5_WORDS, 5)
    return min(max(seconds, READ_ALOUD_MIN_SECONDS), READ_ALOUD_MAX_SECONDS)


def with_extra_time(seconds: int, extra_time_pct: int) -> int:
    """Seconds stretched by an extra-time accommodation (S5), rounded up."""
    return _ceil_div(seconds * (100 + extra_time_pct), 100)


def turn_seconds(
    timings: Timings,
    *,
    read_aloud: int = TYPICAL_READ_ALOUD_SECONDS,
    extra_time_pct: int = 0,
) -> int:
    """One question or follow-up: read aloud, think, answer, save.

    Extra time stretches only the thinking and answer time (section 11,
    Accommodation.extra_time_pct and Turn.answer_deadline).
    """
    student_time = with_extra_time(
        timings.thinking_seconds + timings.answer_seconds, extra_time_pct
    )
    return read_aloud + student_time + SAVE_SECONDS


def max_follow_ups(timings: Timings) -> int:
    """The most follow-ups one viva can have: the per-viva limit, or fewer when
    the per-question limit allows less over 8 questions."""
    return min(timings.follow_ups_per_viva, QUESTIONS_PER_VIVA * timings.follow_ups_per_question)


def longest_viva_seconds(timings: Timings, *, extra_time_pct: int = 0) -> int:
    """(8 questions + max follow-ups) x turn length (section 6 table)."""
    turns = QUESTIONS_PER_VIVA + max_follow_ups(timings)
    return turns * turn_seconds(timings, extra_time_pct=extra_time_pct)


def standard_viva_minutes(timings: Timings) -> int:
    """About 60-65% of the longest viva, to the nearest minute."""
    share, whole = _STANDARD_SHARE
    seconds = _ceil_div(longest_viva_seconds(timings) * share, whole)
    return (seconds + 30) // 60


def slot_minutes(timings: Timings) -> int:
    """The longest viva rounded up to the next 5 minutes (S13)."""
    return _round_up_to_5_minutes(longest_viva_seconds(timings))


def grace_minutes(timings: Timings, *, max_extra_time_pct: int = 0) -> int:
    """How long a started viva may run after the window closes: the longest viva
    with the largest extra time, plus 15 minutes, rounded up to the next 5."""
    longest = longest_viva_seconds(timings, extra_time_pct=max_extra_time_pct)
    return _round_up_to_5_minutes(longest + GRACE_MARGIN_MINUTES * 60)


def suggested_cap(timings: Timings) -> int:
    """How many vivas can run at once inside the provider's per-minute limit (M19).

    One viva makes one follow-up call per turn, so shorter turns mean more
    tokens a minute and a lower cap.
    """
    share, whole = _TOKENS_PER_MINUTE_SHARE
    # cap = (limit x share) / (tokens per call x 60 / turn), kept in whole numbers.
    cap = (PROVIDER_TOKENS_PER_MINUTE * share * turn_seconds(timings)) // (
        whole * TOKENS_PER_FOLLOW_UP_CALL * 60
    )
    low, high = CONCURRENCY_CAP_RANGE
    return min(max(cap, low), high)


def longest_possible_viva_seconds() -> int:
    """The longest viva with the longest timings a lecturer can set (section 6)."""
    return longest_viva_seconds(LONGEST_TIMINGS)


def estimate(timings: Timings, *, max_extra_time_pct: int = 0) -> Estimate:
    """Every value the timing estimate on Assignment settings (L6) shows."""
    longest = longest_viva_seconds(timings)
    return Estimate(
        turn_seconds=turn_seconds(timings),
        follow_ups=max_follow_ups(timings),
        longest_seconds=longest,
        longest_minutes=_ceil_div(longest, 60),
        standard_minutes=standard_viva_minutes(timings),
        slot_minutes=slot_minutes(timings),
        grace_minutes=grace_minutes(timings, max_extra_time_pct=max_extra_time_pct),
        suggested_cap=suggested_cap(timings),
    )
