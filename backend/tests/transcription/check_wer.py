#!/usr/bin/env python
"""Transcription accuracy check (PBI-44): run 20 test recordings through Whisper and calculate WER."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from vivacode.ai.router import LLMRouter


@dataclass(frozen=True)
class TranscriptionResult:
    """Result of transcribing one recording."""

    filename: str
    ground_truth: str
    predicted: str
    wer: float


def _word_error_rate(reference: str, hypothesis: str) -> float:
    """Calculate Word Error Rate (WER) using Levenshtein distance."""
    ref_words = reference.lower().split()
    hyp_words = hypothesis.lower().split()

    if not ref_words:
        return 0.0 if not hyp_words else 1.0

    matrix = [[0] * (len(hyp_words) + 1) for _ in range(len(ref_words) + 1)]
    for i in range(len(ref_words) + 1):
        matrix[i][0] = i
    for j in range(len(hyp_words) + 1):
        matrix[0][j] = j

    for i in range(1, len(ref_words) + 1):
        for j in range(1, len(hyp_words) + 1):
            cost = 0 if ref_words[i - 1] == hyp_words[j - 1] else 1
            matrix[i][j] = min(
                matrix[i - 1][j] + 1,
                matrix[i][j - 1] + 1,
                matrix[i - 1][j - 1] + cost,
            )

    wer = matrix[len(ref_words)][len(hyp_words)] / len(ref_words)
    return min(wer, 2.0)


def check_wer(recordings_dir: Path, transcripts_dir: Path, router: LLMRouter | None = None) -> list[TranscriptionResult]:
    """Transcribe recordings and compare with ground truth transcripts."""
    results: list[TranscriptionResult] = []
    audio_files = [f for f in recordings_dir.glob("*.*") if f.suffix in (".wav", ".m4a", ".mp3", ".ogg")]

    print(f"Found {len(audio_files)} audio files to check")

    for audio_path in sorted(audio_files):
        transcript_path = transcripts_dir / f"{audio_path.stem}.txt"
        if not transcript_path.exists():
            print(f"Warning: No transcript for {audio_path.name}", file=sys.stderr)
            continue

        ground_truth = transcript_path.read_text(encoding="utf-8").strip()
        if not ground_truth:
            continue

        predicted = ""
        if router is not None:
            lang = "vi" if "vi_" in audio_path.name or "_vi" in audio_path.name else "en"
            try:
                transcript = router.transcribe(audio_path.read_bytes(), lang)
                predicted = transcript.text
            except Exception as e:
                print(f"Error transcribing {audio_path.name}: {e}", file=sys.stderr)

        wer = _word_error_rate(ground_truth, predicted)
        results.append(TranscriptionResult(audio_path.name, ground_truth, predicted, wer))
        print(f"{audio_path.name}: WER = {wer:.1%}")

    return results


def save_results(results: list[TranscriptionResult], output_path: Path) -> None:
    """Save results to JSON file."""
    data = {
        "check_timestamp": datetime.now(UTC).isoformat(),
        "total_recordings": len(results),
        "average_wer": sum(r.wer for r in results) / len(results) if results else 0.0,
        "results": [
            {"filename": r.filename, "ground_truth": r.ground_truth, "predicted": r.predicted, "wer": r.wer}
            for r in results
        ],
    }
    output_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"\nResults saved to {output_path}")
    print(f"Average WER: {data['average_wer']:.1%}")


def main() -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description="Check transcription accuracy (WER)")
    parser.add_argument("recordings_dir", type=Path, nargs="?", default=Path("tests/transcription/recordings"))
    parser.add_argument("transcripts_dir", type=Path, nargs="?", default=Path("tests/transcription/transcripts"))
    parser.add_argument("--output", type=Path, default=Path("tests/transcription/wer_results.json"))
    args = parser.parse_args()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    results = check_wer(args.recordings_dir, args.transcripts_dir)

    if not results:
        print("No results", file=sys.stderr)
        return 1

    save_results(results, args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
