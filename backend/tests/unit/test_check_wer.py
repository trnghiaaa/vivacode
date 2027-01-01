"""The word error rate script (PBI-44), with a stand-in for Whisper."""

from pathlib import Path
from types import SimpleNamespace

from tests.transcription.check_wer import check_wer, word_errors, words


def test_words_and_errors() -> None:
    assert words("Hàm này, trả về!") == ["hàm", "này", "trả", "về"]
    assert word_errors(["a", "b", "c"], ["a", "b", "c"]) == 0
    assert word_errors(["a", "b", "c"], ["a", "x", "c", "d"]) == 2
    assert word_errors(["a", "b"], []) == 2


def test_overall_rate_over_recordings_that_have_a_transcript(tmp_path: Path) -> None:
    (tmp_path / "one.webm").write_bytes(b"audio")
    (tmp_path / "one.txt").write_text("it returns the total", encoding="utf-8")
    (tmp_path / "unlabelled.wav").write_bytes(b"audio")
    router = SimpleNamespace(transcribe=lambda *_a, **_k: SimpleNamespace(text="It returns total."))

    report = check_wer(tmp_path, tmp_path, router, "en")

    assert (report["recordings"], report["wer"]) == (1, 0.25)
