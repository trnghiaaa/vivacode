"""Response delay checked against Whisper's segment timestamps (PBI-25, design section 6).

The browser marks speech from the mic level, so a cough or a click can look like speech.
"""

from __future__ import annotations

from vivacode.viva.transcription import NO_SPEECH_PROB_THRESHOLD

Segments = tuple[dict[str, float | str], ...]


def _speech_spans(segments: Segments) -> list[tuple[float, float]]:
    """Start and end, in seconds, of the segments Whisper heard words in."""
    return [
        (float(segment["start"]), float(segment["end"]))
        for segment in segments
        if "start" in segment
        and "end" in segment
        and str(segment.get("text", "")).strip()
        and float(segment.get("no_speech_prob", 0.0)) < NO_SPEECH_PROB_THRESHOLD
    ]


def confirm_speech_start_ms(client_ms: int | None, segments: Segments) -> int | None:
    """The browser's mark, moved later when Whisper heard no words until after it."""
    if client_ms is None:
        return None
    spans = _speech_spans(segments)
    if not spans:
        return client_ms
    return max(client_ms, round(min(start for start, _ in spans) * 1000))


def speech_seconds(segments: Segments, clip_seconds: float | None) -> float | None:
    """Seconds of speech; the clip's length when Whisper gives no timestamps."""
    spans = _speech_spans(segments)
    if not spans:
        return clip_seconds
    return sum(end - start for start, end in spans)
