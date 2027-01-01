"""Integrity flags raised when a viva is scored (PBI-32, design section 6).

Flags are for the lecturer, never penalties. `silent_audio`, `short_answer`, `injection`,
`needs_audio_review` and `incomplete` are raised earlier, where their evidence is.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from statistics import median
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from vivacode.models import IntegrityEvent, Turn

SLOW_START_MS = 10_000
LONG_PAUSE_MS = 8_000
TRACE_ALLOWANCE_MS = 5_000
DELAY_PATTERN_COUNT = 3
REPEATED_RELOAD_COUNT = 2


@dataclass(frozen=True)
class IntegrityFlag:
    type: str
    reason: str
    turn_id: uuid.UUID | None = None


def _delay_flags(
    turns: Sequence[Turn], question_types: Mapping[uuid.UUID, str], extra_time_pct: int
) -> list[IntegrityFlag]:
    answers = sorted((t for t in turns if t.kind == "answer"), key=lambda t: t.seq)
    spoken = [t for t in answers if not (t.no_answer or t.silent)]
    delays = [t.speech_start_ms for t in spoken if t.speech_start_ms is not None]
    scale = (100 + extra_time_pct) / 100

    flags: list[IntegrityFlag] = []
    earlier: list[int] = []
    for turn in spoken:
        delay = turn.speech_start_ms
        if delay is not None:
            # The first answer has nothing earlier, so it is compared with the rest.
            baseline = earlier or delays[1:]
            allowance = TRACE_ALLOWANCE_MS if question_types.get(turn.question_id) == "trace" else 0
            if (
                baseline
                and delay > (SLOW_START_MS + allowance) * scale
                and delay > 2 * median(baseline)
            ):
                flags.append(
                    IntegrityFlag(
                        "slow_start",
                        f"Started speaking after {delay // 1000} s; this student's usual "
                        f"delay is {int(median(baseline)) // 1000} s.",
                        turn.id,
                    )
                )
            earlier.append(delay)
        pause = turn.longest_pause_ms
        if pause is not None and pause > LONG_PAUSE_MS * scale:
            flags.append(
                IntegrityFlag(
                    "long_pause", f"Paused for {pause // 1000} s during the answer.", turn.id
                )
            )

    if len(flags) >= DELAY_PATTERN_COUNT:
        flags.append(
            IntegrityFlag("delay_pattern", f"{len(flags)} slow starts or long pauses in one viva.")
        )
    return flags


def _event_flags(events: Sequence[IntegrityEvent]) -> list[IntegrityFlag]:
    flags: list[IntegrityFlag] = []
    ordered = sorted(events, key=lambda e: e.at)

    # One flag per turn, so each shows at its moment in the timeline.
    for flag_type, event_types, reason in (
        ("left_page", ("tab_hidden", "blur"), "The viva tab was hidden or lost focus."),
        ("left_fullscreen", ("fullscreen_exit",), "The viva left fullscreen."),
    ):
        turn_ids = dict.fromkeys(e.turn_id for e in ordered if e.type in event_types)
        flags.extend(IntegrityFlag(flag_type, reason, turn_id) for turn_id in turn_ids)

    second_tab = next((e for e in ordered if e.type == "second_tab"), None)
    if second_tab is not None:
        flags.append(
            IntegrityFlag(
                "second_tab", "The viva was opened in another tab or device.", second_tab.turn_id
            )
        )

    # `counted: False` marks a reload with no question open.
    reloads = sum(1 for e in ordered if e.type == "reload" and e.detail.get("counted") is not False)
    if reloads >= REPEATED_RELOAD_COUNT:
        flags.append(IntegrityFlag("repeated_reloads", f"Reloaded or reconnected {reloads} times."))
    return flags


def integrity_flags(
    turns: Sequence[Turn],
    events: Sequence[IntegrityEvent],
    question_types: Mapping[uuid.UUID, str],
    extra_time_pct: int = 0,
) -> list[IntegrityFlag]:
    """Every flag that needs the whole viva. `extra_time_pct` scales the time thresholds."""
    flags = [
        IntegrityFlag("no_answer", "No speech was recorded for this question.", turn.id)
        for turn in turns
        if turn.kind == "answer"
        and (turn.no_answer or (turn.silent and not turn.needs_audio_review))
    ]
    return flags + _delay_flags(turns, question_types, extra_time_pct) + _event_flags(events)
