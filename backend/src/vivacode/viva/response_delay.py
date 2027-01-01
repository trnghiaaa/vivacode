"""Calculate response delay flags based on Whisper segments and client reports (PBI-25, design section 6).

Response delay is the time from when recording starts (end of thinking time or "Start answering now")
to the student's first speech. Measured from Whisper segment timestamps, so coughs and clicks don't count.
Paired with the student's own median to detect patterns and flag slow responses relative to their norm.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from vivacode.models import Turn, VivaSession


@dataclass(frozen=True)
class ResponseMetrics:
    """Measured response timing for one answer."""

    speech_start_ms: int | None
    longest_pause_ms: int | None
    pauses_ms: list[int] | None


def get_response_metrics(turn: Turn) -> ResponseMetrics:
    """Extract response timing data from a turn."""
    return ResponseMetrics(
        speech_start_ms=turn.speech_start_ms,
        longest_pause_ms=turn.longest_pause_ms,
        pauses_ms=turn.pauses_ms or [],
    )


def calculate_median_response_delay(response_times: list[int | None]) -> int | None:
    """Calculate the median response time, filtering out None values and silences.

    Used to establish each student's baseline for comparison with individual answers.
    A naturally slow speaker is compared with themselves, not with others (design section 6).
    """
    valid_times = [t for t in response_times if t is not None]
    if not valid_times:
        return None
    sorted_times = sorted(valid_times)
    mid = len(sorted_times) // 2
    if len(sorted_times) % 2 == 0:
        return (sorted_times[mid - 1] + sorted_times[mid]) // 2
    return sorted_times[mid]


def calculate_median_longest_pause(pauses: list[int | None]) -> int | None:
    """Calculate the median longest pause in answers (design section 6)."""
    valid_pauses = [p for p in pauses if p is not None]
    if not valid_pauses:
        return None
    sorted_pauses = sorted(valid_pauses)
    mid = len(sorted_pauses) // 2
    if len(sorted_pauses) % 2 == 0:
        return (sorted_pauses[mid - 1] + sorted_pauses[mid]) // 2
    return sorted_pauses[mid]
