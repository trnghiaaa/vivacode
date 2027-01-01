"""A cough or a click never counts as speech (PBI-25, design section 6)."""

from vivacode.viva.response_delay import confirm_speech_start_ms, speech_seconds


def _segment(start: float, end: float, text: str = "words", no_speech: float = 0.1) -> dict:
    return {"start": start, "end": end, "text": text, "no_speech_prob": no_speech}


def test_a_cough_before_speaking_is_not_the_start() -> None:
    cough = _segment(0.5, 0.9, "(cough)", no_speech=0.9)
    assert confirm_speech_start_ms(500, (cough, _segment(12.0, 15.0))) == 12_000


def test_a_click_with_no_words_is_not_the_start() -> None:
    click = _segment(0.2, 0.3, " ")
    assert confirm_speech_start_ms(200, (click, _segment(6.0, 9.0))) == 6000


def test_the_browser_mark_is_kept_when_it_is_later_or_whisper_gives_nothing() -> None:
    assert confirm_speech_start_ms(3000, (_segment(0.0, 5.0),)) == 3000
    assert confirm_speech_start_ms(3000, ()) == 3000
    assert confirm_speech_start_ms(None, (_segment(1.0, 5.0),)) is None


def test_speech_seconds_leaves_out_noise() -> None:
    noise = _segment(0.0, 20.0, no_speech=0.9)
    assert speech_seconds((noise, _segment(20.0, 22.5)), 30.0) == 2.5
    assert speech_seconds((), 3.0) == 3.0
    assert speech_seconds((), None) is None
