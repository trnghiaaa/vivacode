"""Silence detection and text hiding for one transcribed answer (PBI-21)."""

from vivacode.viva.transcription import build_outcome, decide_silence


def test_decide_silence_true_when_the_browser_reports_no_mic_level() -> None:
    assert decide_silence(client_reported_silence=True, segments=()) is True


def test_decide_silence_true_when_whisper_no_speech_score_is_high() -> None:
    segments = ({"no_speech_prob": 0.9}, {"no_speech_prob": 0.8})
    assert decide_silence(client_reported_silence=False, segments=segments) is True


def test_decide_silence_true_when_transcript_is_whitespace_only() -> None:
    assert (
        decide_silence(
            client_reported_silence=False,
            segments=(),
            transcribed_text="   \n  ",
        )
        is True
    )


def test_decide_silence_false_when_whisper_is_confident_speech_was_heard() -> None:
    segments = ({"no_speech_prob": 0.05}, {"no_speech_prob": 0.1})
    assert decide_silence(client_reported_silence=False, segments=segments) is False


def test_decide_silence_lets_whisper_keep_quiet_speech_when_mic_reports_silence() -> None:
    segments = ({"no_speech_prob": 0.08}, {"no_speech_prob": 0.12})
    assert (
        decide_silence(
            client_reported_silence=True,
            segments=segments,
            transcribed_text="I checked the cache before hitting the database.",
        )
        is False
    )


def test_build_outcome_keeps_quiet_speech_when_mic_reports_silence_but_whisper_hears_speech() -> (
    None
):
    outcome = build_outcome(
        transcribed_text="I checked the cache before hitting the database.",
        segments=({"no_speech_prob": 0.08},),
        client_reported_silence=True,
        transcription_failed=False,
    )
    assert outcome.silent is False
    assert outcome.text == "I checked the cache before hitting the database."
    assert outcome.needs_audio_review is False


def test_decide_silence_false_with_no_signal_at_all() -> None:
    assert decide_silence(client_reported_silence=False, segments=()) is False


def test_build_outcome_hides_invented_text_on_a_silent_clip() -> None:
    outcome = build_outcome(
        transcribed_text="Thank you.",
        segments=({"no_speech_prob": 0.95},),
        client_reported_silence=False,
        transcription_failed=False,
    )
    assert outcome.text is None
    assert outcome.silent is True
    assert outcome.needs_audio_review is False


def test_build_outcome_keeps_text_for_real_speech() -> None:
    outcome = build_outcome(
        transcribed_text="It retries after a timeout.",
        segments=({"no_speech_prob": 0.05},),
        client_reported_silence=False,
        transcription_failed=False,
    )
    assert outcome.text == "It retries after a timeout."
    assert outcome.silent is False


def test_build_outcome_flags_needs_audio_review_on_failure_without_guessing_silence() -> None:
    outcome = build_outcome(
        transcribed_text=None,
        segments=(),
        client_reported_silence=False,
        transcription_failed=True,
    )
    assert outcome.text is None
    assert outcome.needs_audio_review is True
    assert outcome.silent is False
