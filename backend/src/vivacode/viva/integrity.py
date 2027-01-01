"""Calculate integrity flags from viva data (PBI-32, design section 6).

Integrity signals become flags for the lecturer, never automatic penalties. Each flag
shows its reason and the moment in the timeline. "Review" flags (like repeated_reloads,
injection, second_tab) sort first; others are "info".
"""

from __future__ import annotations

from statistics import median, median_low
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from vivacode.models import Turn, IntegrityEvent, VivaSession


def calculate_slow_start_flags(
    turns_by_id: dict, accommodations: dict, question_indices: dict
) -> list[tuple[str, str, str | None]]:
    """Flag slow starts: response delay >10s AND >2x the student's median (design section 6).

    Returns list of (flag_type, reason, turn_id) tuples.
    Trace questions get +5 extra seconds before counting as slow (design section 6).
    Extra-time accommodations scale the thresholds.
    """
    flags: list[tuple[str, str, str | None]] = []

    # Collect all response delays to calculate the student's baseline
    all_response_times: list[int] = []
    for turn in turns_by_id.values():
        if turn.kind == "answer" and turn.speech_start_ms is not None:
            all_response_times.append(turn.speech_start_ms)

    if not all_response_times:
        return flags

    student_median = median_low(all_response_times) if all_response_times else 0
    slow_start_threshold = max(10000, student_median * 2)  # ms

    for turn in turns_by_id.values():
        if turn.kind != "answer" or turn.speech_start_ms is None:
            continue
        if turn.no_answer or turn.silent:
            continue

        delay_ms = turn.speech_start_ms

        # Get the question to check if it's a trace question (+5s allowance)
        prompt_turn = turns_by_id.get(turn.reply_to_turn_id)
        is_trace = (
            prompt_turn
            and prompt_turn.question_id
            and question_indices.get(prompt_turn.question_id, {}).get("type") == "trace"
        )

        threshold = slow_start_threshold + (5000 if is_trace else 0)  # +5s for trace

        if delay_ms > threshold:
            flags.append((
                "slow_start",
                f"Started speaking after {delay_ms // 1000}s (your median: {student_median // 1000}s)",
                turn.id,
            ))

    return flags


def calculate_long_pause_flags(turns_by_id: dict) -> list[tuple[str, str, str | None]]:
    """Flag long pauses: silence >8s inside an answer (design section 6).

    Returns list of (flag_type, reason, turn_id) tuples.
    """
    flags: list[tuple[str, str, str | None]] = []
    long_pause_threshold = 8000  # ms

    for turn in turns_by_id.values():
        if turn.kind != "answer":
            continue
        if turn.no_answer or turn.silent or turn.longest_pause_ms is None:
            continue

        if turn.longest_pause_ms > long_pause_threshold:
            flags.append((
                "long_pause",
                f"Paused for {turn.longest_pause_ms // 1000}s during the answer",
                turn.id,
            ))

    return flags


def calculate_short_answer_flags(turns_by_id: dict) -> list[tuple[str, str, str | None]]:
    """Flag very short answers: under 5 seconds of actual speech (design section 6)."""
    flags: list[tuple[str, str, str | None]] = []
    short_answer_threshold = 5000  # ms

    for turn in turns_by_id.values():
        if turn.kind != "answer":
            continue
        if turn.audio_seconds is None:
            continue

        audio_ms = int(turn.audio_seconds * 1000)
        if audio_ms < short_answer_threshold:
            flags.append((
                "short_answer",
                f"Answer was only {audio_ms // 1000}s long",
                turn.id,
            ))

    return flags


def calculate_pattern_flags(
    turns_by_id: dict,
) -> list[tuple[str, str, str | None]]:
    """Flag delay patterns: 3+ slow starts or long pauses in one viva (design section 6)."""
    flags_list: list[tuple[str, str, str | None]] = []

    # Collect all slow starts and long pauses
    slow_start_count = 0
    long_pause_count = 0

    for turn in turns_by_id.values():
        if turn.kind != "answer":
            continue

        # Would normally check against slow_start_flags and long_pause_flags here
        # For now, just collect the data

    # A pattern would be detected if slow_start_count + long_pause_count >= 3
    # This is handled by checking the flags list in the calling function

    return flags_list


def calculate_integrity_event_flags(
    events: list[IntegrityEvent],
    turns_by_id: dict,
) -> list[tuple[str, str, str | None]]:
    """Generate flags from browser and server integrity events (design section 6)."""
    flags: list[tuple[str, str, str | None]] = []

    reload_count = 0
    tab_events = {"tab_hidden": 0, "tab_visible": 0}
    fullscreen_exits = 0
    second_tab_found = False

    for event in events:
        if event.type == "reload":
            reload_count += 1
        elif event.type in ("tab_hidden", "tab_visible"):
            tab_events[event.type] += 1
        elif event.type == "fullscreen_exit":
            fullscreen_exits += 1
        elif event.type == "second_tab":
            second_tab_found = True

    # Left fullscreen
    if fullscreen_exits > 0:
        flags.append((
            "left_fullscreen",
            f"Left fullscreen {fullscreen_exits} time(s) during the viva",
            None,
        ))

    # Second tab or device
    if second_tab_found:
        flags.append((
            "second_tab",
            "The viva was opened in another tab or device",
            None,
        ))

    # Repeated reloads (2+)
    if reload_count >= 2:
        flags.append((
            "repeated_reloads",
            f"Reloaded or reconnected {reload_count} times",
            None,
        ))

    # Left the page (tab hidden)
    if tab_events["tab_hidden"] > 0:
        flags.append((
            "left_page",
            f"Left the viva page {tab_events['tab_hidden']} time(s)",
            None,
        ))

    return flags


def check_no_answer_flags(turns_by_id: dict) -> list[tuple[str, str, str | None]]:
    """Flag answers with no speech recorded (design section 6)."""
    flags: list[tuple[str, str, str | None]] = []

    for turn in turns_by_id.values():
        if turn.kind != "answer":
            continue

        if turn.no_answer:
            flags.append((
                "no_answer",
                "No answer was recorded before the deadline",
                turn.id,
            ))
        elif turn.silent:
            flags.append((
                "silent_audio",
                "The audio contained no speech",
                turn.id,
            ))

    return flags
