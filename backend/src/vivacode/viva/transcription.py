"""Answer transcription (PBI-21, design section 10: Transcribing, Silent or empty answer).

Silence is decided from the browser's own mic-level read and Whisper's
no-speech score, never from whether text came back, because Whisper can
invent words such as "Thank you." for a silent clip.
"""

from __future__ import annotations

from dataclasses import dataclass

NO_SPEECH_PROB_THRESHOLD = 0.6


@dataclass(frozen=True)
class TranscriptionOutcome:
    text: str | None
    silent: bool
    needs_audio_review: bool


def decide_silence(
    *,
    client_reported_silence: bool,
    segments: tuple[dict[str, float | str], ...],
    transcribed_text: str | None = None,
) -> bool:
    """True when the browser's mic level, Whisper's average no-speech score
    across segments, or an empty transcript says there was no real speech."""
    if client_reported_silence:
        return True
    if transcribed_text is not None and not transcribed_text.strip():
        return True
    probs = [
        float(segment["no_speech_prob"]) for segment in segments if "no_speech_prob" in segment
    ]
    if not probs:
        return False
    return (sum(probs) / len(probs)) >= NO_SPEECH_PROB_THRESHOLD


def build_outcome(
    *,
    transcribed_text: str | None,
    segments: tuple[dict[str, float | str], ...],
    client_reported_silence: bool,
    transcription_failed: bool,
) -> TranscriptionOutcome:
    """Decide the stored text, `silent`, and `needs_audio_review` for one answer turn.

    Transcription failure is handled by the caller retrying once through
    LLMRouter.transcribe(); `transcription_failed=True` here means it failed
    even after that retry, so the turn is flagged for audio review instead.
    """
    if transcription_failed:
        return TranscriptionOutcome(
            text=None, silent=client_reported_silence, needs_audio_review=True
        )
    silent = decide_silence(
        client_reported_silence=client_reported_silence,
        segments=segments,
        transcribed_text=transcribed_text,
    )
    # Any invented text (e.g. Whisper's "Thank you." on a silent clip) is hidden.
    text = None if silent else transcribed_text
    return TranscriptionOutcome(text=text, silent=silent, needs_audio_review=False)
