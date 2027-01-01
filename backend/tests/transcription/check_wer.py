"""Word error rate of the real transcription model on test recordings (PBI-44, PBI-70).

Put recordings in tests/transcription/audio/ (never in Git) and what was said in
tests/transcription/expected/<same name>.txt, then run from backend/:

    uv run python tests/transcription/check_wer.py
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path

from sqlalchemy.orm import Session

from vivacode.ai.router import LLMRouter, get_router
from vivacode.config import get_settings
from vivacode.db import create_db_engine

HERE = Path(__file__).resolve().parent
CONTENT_TYPES = {
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".mp4": "audio/mp4",
    ".ogg": "audio/ogg",
    ".wav": "audio/wav",
    ".webm": "audio/webm",
}


def words(text: str) -> list[str]:
    """Lower-case words without punctuation; NFC keeps Vietnamese accents whole."""
    return re.sub(r"[^\w\s]", " ", unicodedata.normalize("NFC", text).casefold()).split()


def word_errors(reference: list[str], hypothesis: list[str]) -> int:
    """Fewest substitutions, insertions and deletions turning one list into the other."""
    row = list(range(len(hypothesis) + 1))
    for i, expected in enumerate(reference, start=1):
        previous, row[0] = row[0], i
        for j, actual in enumerate(hypothesis, start=1):
            previous, row[j] = (
                row[j],
                min(row[j] + 1, row[j - 1] + 1, previous + (expected != actual)),
            )
    return row[-1]


def check_wer(audio_dir: Path, expected_dir: Path, router: LLMRouter, language: str) -> dict:
    results = []
    for path in sorted(audio_dir.iterdir()):
        content_type = CONTENT_TYPES.get(path.suffix.lower())
        if content_type is None:
            continue
        expected = expected_dir / f"{path.stem}.txt"
        if not expected.is_file():
            print(f"Skipped {path.name}: no {expected.name}")
            continue
        reference = words(expected.read_text(encoding="utf-8"))
        if not reference:
            print(f"Skipped {path.name}: {expected.name} is empty")
            continue
        transcript = router.transcribe(
            path.read_bytes(), language, filename=path.name, content_type=content_type
        )
        errors = word_errors(reference, words(transcript.text))
        results.append(
            {
                "file": path.name,
                "errors": errors,
                "words": len(reference),
                "wer": errors / len(reference),
                "transcript": transcript.text,
            }
        )
    total = sum(r["words"] for r in results)
    return {
        "recordings": len(results),
        "wer": sum(r["errors"] for r in results) / total if total else None,
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure transcription word error rate.")
    parser.add_argument("--audio", type=Path, default=HERE / "audio")
    parser.add_argument("--expected", type=Path, default=HERE / "expected")
    parser.add_argument("--language", default="en")
    args = parser.parse_args()

    settings = get_settings()
    if settings.llm_provider_override == "fake":
        parser.error("LLM_PROVIDER_OVERRIDE=fake measures nothing; unset it.")
    with Session(create_db_engine(settings.database_url)) as session:
        report = check_wer(args.audio, args.expected, get_router(session, settings), args.language)
        session.commit()
    if not report["recordings"]:
        parser.error(f"No recordings with transcripts found in {args.audio}.")

    # Saved beside the recordings, which Git ignores: transcripts are people's words.
    output = args.audio / "wer_results.json"
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    for result in report["results"]:
        print(f"{result['file']}: {result['wer']:.1%}")
    print(f"Overall WER on {report['recordings']} recordings: {report['wer']:.1%}")
    print(f"Saved {output}")


if __name__ == "__main__":
    main()
